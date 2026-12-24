"""Debug Lab activities: signing people into Debug Lab, the signed results it sends back, and
what they complete and score here."""

from __future__ import annotations

import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.activities import registry
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.certification import scoring
from apps.certification import services as certs
from apps.debug_lab import signing
from apps.debug_lab.models import DebugLabResult
from apps.enrollment.models import ModuleExclusion
from apps.progress import reporting, summary
from apps.progress import services as progress
from apps.progress.models import ActivityProgress
from tests.enrollment_helpers import pin

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

SECRET = "s" * 48


@pytest.fixture
def connected(settings):
    settings.DEBUG_LAB_URL = "https://lab.example.test/training/"
    settings.DEBUG_LAB_SECRET = SECRET
    return settings


def lab_course(make_role_user, *, title="Lab course"):
    """Module "Lab": lesson "MySQL" (Debug Lab mysql/A), lesson "Postgres" (postgres/B).
    Module "Later": a reading."""
    author = make_role_user(Role.Name.TRAINER, username=f"a-{title}", email=f"a-{title}@e.com")
    admin = make_role_user(Role.Name.ADMIN, username=f"adm-{title}", email=f"adm-{title}@e.com")
    course = catalog.create_course(title=title, user=author)
    version = catalog.open_version(course)
    assert version is not None and version.root_node is not None
    lab = catalog.add_node(version.root_node, title="Lab")
    mysql_lesson = catalog.add_node(lab, title="MySQL")
    mysql = Activity.objects.create(
        content_node=mysql_lesson,
        activity_type="debug_lab",
        title="MySQL Part A",
        config={"source": "mysql", "part": "A"},
        max_attempts=0,
    )
    pg_lesson = catalog.add_node(lab, title="Postgres")
    postgres = Activity.objects.create(
        content_node=pg_lesson,
        activity_type="debug_lab",
        title="Postgres Part B",
        config={"source": "postgres", "part": "B"},
        max_attempts=0,
    )
    later = catalog.add_node(version.root_node, title="Later")
    later_lesson = catalog.add_node(later, title="Reading")
    Activity.objects.create(
        content_node=later_lesson,
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    version.publish(admin)
    return {
        "course": course,
        "version": version,
        "lab": lab,
        "mysql": mysql,
        "postgres": postgres,
        "mysql_lesson": mysql_lesson,
        "admin": admin,
    }


@pytest.fixture
def world(make_role_user):
    return lab_course(make_role_user)


@pytest.fixture
def ann(make_role_user):
    return make_role_user(Role.Name.LEARNER, username="ann", email="ann@example.com")


def report(user, *results, at=None, see=False, email=None) -> dict:
    return {
        "v": 1,
        "sub": str(user.pk),
        "email": email or user.email,
        "snapshot_at": (at or timezone.now()).isoformat(),
        "interns_see_scores": see,
        "results": list(results),
    }


def mysql(done, total, *, graded=0, points=0.0, out_of=0.0, incidents=None) -> dict:
    return {
        "source": "mysql",
        "part": "A",
        "done": done,
        "total": total,
        "graded": graded,
        "trainer_sum": points,
        "trainer_max": out_of,
        "incidents": incidents or [],
    }


def send(client, payload, *, ts=None, secret_ok=True):
    body = json.dumps(payload).encode()
    ts = int(time.time()) if ts is None else ts
    sig = signing.sign_body(body, ts) if secret_ok else "0" * 64
    return client.post(
        reverse("debug_lab:results"),
        data=body,
        content_type="application/json",
        HTTP_X_DEBUGLAB_TIMESTAMP=str(ts),
        HTTP_X_DEBUGLAB_SIGNATURE=sig,
    )


def state(user, activity) -> str | None:
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    return row.state if row else None


# ------------------------------------------------------------------------- the activity type


class TestTheActivityType:
    def test_needs_a_source_and_a_part_that_exist_in_debug_lab(self):
        assert (
            registry.validate_config("debug_lab", {"source": "mysql", "part": "A"}, strict=True)
            == []
        )
        assert registry.validate_config(
            "debug_lab", {"source": "s3", "part": "B"}, strict=True
        ) == ["Amazon S3 has only Level 1 in Debug Lab."]
        assert registry.validate_config("debug_lab", {}, strict=True)

    def test_until_debug_lab_is_connected_it_never_holds_a_lesson_up(self, settings):
        config = {"source": "mysql", "part": "A"}
        settings.DEBUG_LAB_URL, settings.DEBUG_LAB_SECRET = "https://lab.example.test/", ""
        assert not registry.is_completable("debug_lab", config)
        settings.DEBUG_LAB_SECRET = SECRET
        assert registry.is_completable("debug_lab", config)

    def test_the_learner_can_never_mark_it_complete_or_reset_it(self, connected, world, ann):
        pin(ann, world["version"])
        with pytest.raises(progress.NotCompletable, match="completes in Debug Lab"):
            progress.complete_activity(ann, world["mysql"].pk)
        with pytest.raises(progress.NotCompletable, match="recorded in Debug Lab"):
            progress.reset_attempts_for(ann, world["mysql"].pk)


# ------------------------------------------------------------------------- signing in


class TestLaunch:
    def url(self, **params):
        return reverse("debug_lab:launch") + (
            "?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else ""
        )

    def token(self, response):
        query = parse_qs(urlparse(response["Location"]).query)
        return signing.read_launch_token(query["t"][0])

    def test_from_a_lesson_it_signs_the_intern_in_and_opens_that_lab(
        self, connected, world, ann, client
    ):
        pin(ann, world["version"])
        client.force_login(ann)
        response = client.get(self.url(activity=world["mysql"].pk))
        assert response.status_code == 302
        assert response["Location"].startswith("https://lab.example.test/training/sso?t=")
        assert response["Cache-Control"] == "no-store"
        claims = self.token(response)
        assert claims["sub"] == str(ann.pk) and claims["email"] == "ann@example.com"
        assert claims["role"] == "intern" and claims["next"] == "/lab/mysql/A"
        assert claims["exp"] - time.time() <= signing.TOKEN_SECONDS and claims["jti"]

    @pytest.mark.parametrize(
        "page, path",
        [
            ("guide", "/guide"),
            ("destination", "/destination"),
            ("helper", "/helper"),
            ("logs", "/logs"),
        ],
    )
    def test_a_lesson_link_can_open_a_debug_lab_page(self, connected, ann, client, page, path):
        client.force_login(ann)
        response = client.get(self.url(page=page))
        assert response.status_code == 302
        claims = self.token(response)
        assert claims["role"] == "intern" and claims["next"] == path

    def test_an_unknown_page_is_404(self, connected, ann, client):
        client.force_login(ann)
        assert client.get(self.url(page="admin")).status_code == 404

    def test_a_tampered_token_is_refused(self, connected):
        token = signing.launch_token({"sub": "1", "role": "intern"})
        body, _, sig = token.partition(".")
        with pytest.raises(ValueError):
            signing.read_launch_token(body + "x." + sig)

    def test_only_on_a_course_they_are_on(self, connected, world, ann, client):
        client.force_login(ann)  # not enrolled
        assert client.get(self.url(activity=world["mysql"].pk)).status_code == 404

    def test_the_trainer_view_is_for_people_who_see_results(
        self, connected, ann, make_role_user, client
    ):
        client.force_login(ann)
        assert client.get(self.url(**{"as": "trainer"})).status_code == 403
        trainer = make_role_user(Role.Name.TRAINER, username="t", email="t@example.com")
        client.force_login(trainer)
        response = client.get(self.url(**{"as": "trainer"}))
        claims = self.token(response)
        assert claims["role"] == "trainer" and claims["next"] == "/admin"

    def test_the_nav_link_opens_the_trainer_view_for_trainers(
        self, connected, ann, make_role_user, client
    ):
        def nav(user):
            client.force_login(user)
            return client.get(reverse("accounts_api:session")).json()["user"]["debug_lab_url"]

        trainer = make_role_user(Role.Name.TRAINER, username="t2", email="t2@example.com")
        assert nav(ann) == "/api/v1/debug-lab/launch/"
        assert nav(trainer) == "/api/v1/debug-lab/launch/?as=trainer"

    def test_not_connected_is_a_plain_link_and_not_set_up_is_404(
        self, settings, world, ann, client
    ):
        pin(ann, world["version"])
        client.force_login(ann)
        settings.DEBUG_LAB_URL, settings.DEBUG_LAB_SECRET = "/debug-lab/", ""
        response = client.get(self.url(activity=world["mysql"].pk))
        assert response["Location"] == "/debug-lab/lab/mysql/A"
        settings.DEBUG_LAB_URL = ""
        assert client.get(self.url()).status_code == 404


# ------------------------------------------------------------------------- results


class TestResults:
    def test_unsigned_wrongly_signed_or_stale_reports_are_refused(
        self, connected, world, ann, client
    ):
        payload = report(ann, mysql(5, 5))
        assert (
            client.post(
                reverse("debug_lab:results"),
                data=json.dumps(payload),
                content_type="application/json",
            ).status_code
            == 401
        )
        assert send(client, payload, secret_ok=False).status_code == 401
        assert send(client, payload, ts=int(time.time()) - signing.MAX_SKEW - 5).status_code == 401
        assert not DebugLabResult.objects.exists()

    def test_nothing_is_accepted_without_the_secret(self, settings, world, ann, client):
        settings.DEBUG_LAB_URL, settings.DEBUG_LAB_SECRET = "/debug-lab/", SECRET
        body = json.dumps(report(ann, mysql(5, 5))).encode()
        ts = int(time.time())
        sig = signing.sign_body(body, ts)
        settings.DEBUG_LAB_SECRET = ""
        response = client.post(
            reverse("debug_lab:results"), data=body, content_type="application/json",
            HTTP_X_DEBUGLAB_TIMESTAMP=str(ts), HTTP_X_DEBUGLAB_SIGNATURE=sig,
        )  # fmt: skip
        assert response.status_code == 401

    def test_the_email_must_match_the_person(self, connected, world, ann, client):
        assert send(client, report(ann, mysql(1, 5), email="someone@else.com")).status_code == 404

    def test_every_incident_submitted_completes_the_activity(self, connected, world, ann, client):
        pin(ann, world["version"])
        assert send(client, report(ann, mysql(2, 5))).json() == {"stored": 1, "completed": 0}
        assert state(ann, world["mysql"]) == "started"
        assert send(client, report(ann, mysql(5, 5))).json() == {"stored": 1, "completed": 1}
        assert state(ann, world["mysql"]) == "completed"
        assert state(ann, world["postgres"]) is None  # another source and part

    def test_nothing_switched_on_never_completes(self, connected, world, ann, client):
        pin(ann, world["version"])
        send(client, report(ann, mysql(0, 0)))
        assert state(ann, world["mysql"]) is None

    def test_a_repeat_changes_nothing_and_a_late_older_snapshot_takes_nothing_back(
        self, connected, world, ann, client
    ):
        pin(ann, world["version"])
        now = timezone.now()
        send(client, report(ann, mysql(5, 5, graded=1, points=8, out_of=16), at=now))
        send(client, report(ann, mysql(5, 5, graded=1, points=8, out_of=16), at=now))
        send(client, report(ann, mysql(1, 5), at=now - timedelta(minutes=5)))
        row = DebugLabResult.objects.get()
        assert (row.done, row.graded, row.score) == (5, 1, 0.5)

    def test_a_completed_activity_stays_complete(self, connected, world, ann, client):
        pin(ann, world["version"])
        send(client, report(ann, mysql(5, 5)))
        send(client, report(ann, mysql(5, 7)))  # the trainer switched two more on
        assert state(ann, world["mysql"]) == "completed"

    def test_a_switched_off_module_is_not_completed(self, connected, world, ann, client):
        enrollment = pin(ann, world["version"])
        published_lab = world["version"].root_node.children.get(title="Lab")
        ModuleExclusion.objects.create(enrollment=enrollment, node=published_lab)
        send(client, report(ann, mysql(5, 5)))
        assert state(ann, world["mysql"]) is None

    def test_work_reported_before_enrolling_counts_once_enrolled(
        self, connected, world, ann, client
    ):
        send(client, report(ann, mysql(5, 5)))
        assert state(ann, world["mysql"]) is None and DebugLabResult.objects.count() == 1
        with django_on_commit():
            pin(ann, world["version"])
        assert state(ann, world["mysql"]) == "completed"


class django_on_commit:
    """Run on_commit callbacks queued inside the block (tests run in one transaction)."""

    def __enter__(self):
        from django.db import connection

        self.connection = connection
        self.before = len(connection.run_on_commit)
        return self

    def __exit__(self, *exc):
        callbacks = self.connection.run_on_commit[self.before :]
        del self.connection.run_on_commit[self.before :]
        for _, callback, *_ in callbacks:
            callback()
        return False


# ------------------------------------------------------------------------- what pages show


class TestWhatPagesShow:
    def incidents(self):
        return [
            {"id": "MY-A1", "title": "Password changed", "status": "graded", "score": 8, "max": 16}
        ]

    def test_staff_see_the_score_and_the_learner_only_if_debug_lab_allows_it(
        self, connected, world, ann, client
    ):
        enrollment = pin(ann, world["version"])
        send(
            client,
            report(ann, mysql(5, 5, graded=1, points=8, out_of=16, incidents=self.incidents())),
        )
        internal = summary.course_summary(ann, enrollment)["debug_lab"]
        mine = next(d for d in internal if d["activity_id"] == world["mysql"].pk)
        assert (mine["status"], mine["done"], mine["total"], mine["score"]) == (
            "complete",
            5,
            5,
            0.5,
        )
        learner = summary.learner_summary(ann)["courses"][0]["debug_lab"]
        hidden = next(d for d in learner if d["activity_id"] == world["mysql"].pk)
        assert hidden["score"] is None and "score" not in hidden["incidents"][0]
        send(
            client,
            report(
                ann,
                mysql(5, 5, graded=1, points=8, out_of=16, incidents=self.incidents()),
                see=True,
            ),
        )
        shown = next(
            d
            for d in summary.learner_summary(ann)["courses"][0]["debug_lab"]
            if d["activity_id"] == world["mysql"].pk
        )
        assert shown["score"] == 0.5 and shown["incidents"][0]["score"] == 8

    def test_the_lesson_page_gets_the_counts(self, connected, world, ann, client):
        pin(ann, world["version"])
        send(client, report(ann, mysql(3, 5)))
        payload = progress.course_progress(ann, world["version"].pk)
        assert payload["debug_lab"][world["mysql"].pk]["status"] == "in_progress"
        assert payload["debug_lab"][world["postgres"].pk]["status"] == "not_started"

    def test_the_lesson_page_query_count_does_not_grow_with_debug_lab_activities(
        self, connected, make_role_user, ann, django_assert_num_queries
    ):
        one = lab_course(make_role_user, title="One")
        pin(ann, one["version"])
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as small:
            progress.course_progress(ann, one["version"].pk)
        for n in range(3):
            Activity.objects.create(
                content_node=one["mysql"].content_node,
                activity_type="debug_lab",
                title=f"Extra {n}",
                config={"source": "mysql", "part": "A"},
            )
        with CaptureQueriesContext(connection) as big:
            progress.course_progress(ann, one["version"].pk)
        assert len(big) == len(small)

    def test_the_admin_learner_page_and_the_export_show_it(self, connected, world, ann, client):
        pin(ann, world["version"])
        send(client, report(ann, mysql(5, 5, graded=1, points=12, out_of=16)))
        detail = reporting.learner_detail(ann)
        entry = next(
            a for c in detail["courses"] for a in c["activities"] if a["id"] == world["mysql"].pk
        )
        assert entry["debug_lab"]["score"] == 0.75
        rows = [r for r in reporting.export_rows(world["course"].pk) if r[10] == "Debug Lab"]
        assert (
            rows
            and rows[0][0] == "ann@example.com"
            and rows[0][7] == 75
            and rows[0][8] == "Complete"
        )


# ------------------------------------------------------------------------- certificates


class TestCertificateScore:
    def course(self, score):
        return {
            "quizzes": [{"best": 1.0}],
            "practice": [],
            "rated": [],
            "debug_lab": [{"score": score}],
        }

    def test_weight_zero_leaves_the_score_as_it_was(self):
        weights = {"quiz": 1, "practice": 1, "rated": 1, "debug_lab": 0}
        assert scoring.course_score(self.course(0.5), weights)["score"] == 1.0

    def test_a_weight_counts_the_graded_debug_lab_work(self):
        weights = {"quiz": 1, "practice": 0, "rated": 0, "debug_lab": 1}
        assert scoring.course_score(self.course(0.5), weights)["score"] == 0.75
        waiting = scoring.course_score(self.course(None), weights)
        assert waiting["missing"] == ["debug_lab"]

    def test_the_policy_takes_a_debug_lab_weight(self, world):
        policy, changes = certs.set_policy(world["course"], {"weights": {"debug_lab": 2}})
        assert policy.weights["debug_lab"] == 2 and changes["debug_lab"] == [0, 2]


# ------------------------------------------------------------------------- points scorecard


class TestScorecard:
    """Course points + Debug Lab points, added up as they are: no scaling or halving."""

    def test_points_are_added_as_they_are_and_the_percent_is_total_over_possible(self):
        from apps.debug_lab.scorecard import combine

        card = combine(
            {"earned": 80, "possible": 100, "items": 4},
            {"earned": 150, "possible": 200, "incidents": 9},
        )
        assert card["total"] == {"earned": 230, "possible": 300, "percent": 76.7}
        assert card["course"]["earned"] == 80 and card["debug_lab"]["earned"] == 150

    def test_course_points_from_quizzes_tickets_and_ratings(self):
        from apps.debug_lab.scorecard import course_points

        course = {
            "quizzes": [
                {"best": 0.8, "points": 10},  # 8 of 10
                {"best": None, "points": 5},  # not taken: not counted yet
            ],
            "practice": [{"average": 4.0}, {"average": None}],  # 4 of 5
            "rated": [
                {"status": "rated", "last_score": 3},  # 3 of 5
                {"status": "waived", "last_score": 5},  # waived: left out
            ],
        }
        assert course_points(course) == {"earned": 15.0, "possible": 20.0, "items": 3}

    def test_nothing_scored_yet_has_no_percent(self):
        from apps.debug_lab.scorecard import combine

        card = combine({"earned": 0, "possible": 0, "items": 0}, None)
        assert card["total"] == {"earned": 0, "possible": 0, "percent": None}

    def test_debug_lab_points_use_what_debug_lab_counts(self, connected, world, ann, client):
        pin(ann, world["version"])
        payload = report(
            ann, {**mysql(5, 5, graded=1, points=12, out_of=24), "score_sum": 30, "score_max": 48}
        )
        send(client, payload)
        row = DebugLabResult.objects.get(user=ann)
        assert (row.score_sum, row.score_max) == (30, 48)
        enrollment = ann.enrollments.get()
        card = summary.course_summary(ann, enrollment)["scorecard"]
        assert card["debug_lab"] == {"earned": 30, "possible": 48, "incidents": 5}
        assert card["total"]["percent"] == 62.5

    def test_an_older_report_without_score_sum_counts_the_trainers_points(
        self, connected, world, ann, client
    ):
        pin(ann, world["version"])
        send(client, report(ann, mysql(5, 5, graded=1, points=12, out_of=24)))
        row = DebugLabResult.objects.get(user=ann)
        assert (row.score_sum, row.score_max) == (12, 24)

    def test_time_taken_is_kept_and_only_staff_see_the_comparison(
        self, connected, world, ann, client
    ):
        from apps.debug_lab.services import public_item

        pin(ann, world["version"])
        inc = {
            "id": "MY-A1",
            "title": "t",
            "status": "graded",
            "score": 18,
            "max": 24,
            "minutes": 42,
            "avg_minutes": 60,
            "pace": "faster",
            "submitted_at": None,
            "graded_at": None,
        }
        send(
            client,
            report(
                ann,
                mysql(
                    1, 5, incidents=[inc, {**inc, "id": "MY-A2", "pace": "bogus", "minutes": None}]
                ),
            ),
        )
        row = DebugLabResult.objects.get(user=ann)
        assert row.incidents[0]["minutes"] == 42 and row.incidents[0]["pace"] == "faster"
        assert row.incidents[1]["minutes"] is None and row.incidents[1]["pace"] is None
        mine = public_item({"scores_visible": False, "score": 0.5, "incidents": row.incidents})
        assert mine["incidents"][0]["minutes"] == 42 and "pace" not in mine["incidents"][0]

    def test_learners_never_get_the_scorecard(self, connected, world, ann, client):
        pin(ann, world["version"])
        send(client, report(ann, mysql(5, 5, graded=1, points=12, out_of=24)))
        enrollment = ann.enrollments.get()
        assert "scorecard" in summary.course_summary(ann, enrollment)
        assert "scorecard" not in summary.public(summary.course_summary(ann, enrollment))
        assert all("scorecard" not in c for c in summary.learner_summary(ann)["courses"])

    def test_the_dashboard_has_points_columns_sorted_by_total(
        self, connected, world, ann, make_role_user, client
    ):
        from apps.progress import dashboard

        bob = make_role_user(Role.Name.LEARNER, username="bob", email="bob@example.com")
        pin(ann, world["version"])
        pin(bob, world["version"])
        send(client, report(ann, {**mysql(5, 5), "score_sum": 10, "score_max": 40}))
        send(client, report(bob, {**mysql(5, 5), "score_sum": 30, "score_max": 40}))
        rows = dashboard.rows(ordering="-total")
        assert [r["email"] for r in rows] == ["bob@example.com", "ann@example.com"]
        assert rows[0]["points"]["total"] == {"earned": 30, "possible": 40, "percent": 75.0}
        assert rows[1]["total_percent"] == 25.0


class TestScorecardsForDebugLab:
    """GET /api/v1/debug-lab/scorecards/: each learner's course points, for Debug Lab's pages."""

    def get(self, client, *, ts=None, secret_ok=True):
        ts = int(time.time()) if ts is None else ts
        sig = signing.sign_body(b"", ts) if secret_ok else "0" * 64
        return client.get(
            reverse("debug_lab:scorecards"),
            HTTP_X_DEBUGLAB_TIMESTAMP=str(ts),
            HTTP_X_DEBUGLAB_SIGNATURE=sig,
        )

    def test_only_a_signed_fresh_request_gets_them(self, connected, world, ann, client):
        pin(ann, world["version"])
        assert self.get(client, secret_ok=False).status_code == 401
        assert self.get(client, ts=int(time.time()) - 3600).status_code == 401
        assert client.get(reverse("debug_lab:scorecards")).status_code == 401

    def test_nothing_without_the_secret(self, settings, world, ann, client):
        settings.DEBUG_LAB_SECRET = ""
        pin(ann, world["version"])
        assert self.get(client).status_code == 401

    def test_each_learner_with_their_course_points(self, connected, world, ann, client):
        pin(ann, world["version"])
        response = self.get(client)
        assert response.status_code == 200
        rows = response.json()["scorecards"]
        mine = next(r for r in rows if r["email"] == "ann@example.com")
        assert mine["sub"] == str(ann.pk) and mine["course_title"] == "Lab course"
        assert mine["course_earned"] == 0 and mine["course_possible"] == 0
