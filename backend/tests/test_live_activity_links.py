"""Session "After" links to the course's own quiz or mentor-rated activity (`live 0003`):
adding them, what each learner sees (their own copy, and where they stand, by the course page's
rules), what Studio's delete does to them, and the migration's backward step."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.enrollment.models import ModuleExclusion
from apps.live.models import SessionMaterial
from apps.progress import services as progress
from apps.progress.models import ActivityProgress, LessonCompletion, QuizVisibility
from tests import test_live_sessions as _live
from tests.enrollment_helpers import course_with, pin

session_for = _live.session_for
setup = _live.setup
world = _live.world

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


def mentor_rated(lesson, title="Rated task"):
    return Activity.objects.create(
        content_node=lesson, activity_type="manual_sim", title=title, config={"brief": "x"}
    )


def add(client, s, **body):
    return client.post(
        reverse("console_api:live-materials", args=[s.pk]), body, content_type="application/json"
    )


def after_of(user, version, session_id=None):
    data = progress.course_progress(user, version.pk)
    sessions = data.get("live_sessions", [])
    found = [x for x in sessions if session_id is None or x["id"] == session_id]
    return found[0]["after"] if found else []


@pytest.fixture
def linked(setup, client):
    """A session for everyone with Quiz B (lesson B: locked until lesson A is done, in a course
    that goes in order) under After."""
    s = session_for(setup)
    client.force_login(setup["admin"])
    assert (
        add(
            client, s, when="after", kind="activity", title="Quiz B", activity=setup["quiz"].pk
        ).status_code
        == 201
    )
    return s


class TestAdding:
    def test_a_quiz_and_a_mentor_rated_activity_from_the_course(self, setup, client):
        s = session_for(setup, trainer=setup["trainer"])
        rated = mentor_rated(setup["lessons"][0])
        client.force_login(setup["trainer"])
        a = add(client, s, when="after", kind="activity", title="Quiz B", activity=setup["quiz"].pk)
        b = add(client, s, when="after", kind="activity", title="Task", activity=rated.pk)
        assert a.status_code == 201 and b.status_code == 201
        after = b.json()["after"]
        assert [(m["kind"], m["activity"], m["activity_type"]) for m in after] == [
            ("activity", setup["quiz"].pk, "mcq"),
            ("activity", rated.pk, "manual_sim"),
        ]
        row = AuditLog.objects.filter(action="live.material_added").latest("pk")
        assert row.changes["activity"] == rated.pk

    @pytest.mark.parametrize(
        "body, status",
        [
            ({"when": "before"}, 400),  # under After only
            ({"activity": "x"}, 400),
            ({"activity": 999999}, 404),
        ],
    )
    def test_refused_shapes(self, setup, client, body, status):
        s = session_for(setup)
        client.force_login(setup["admin"])
        data = {
            "when": "after",
            "kind": "activity",
            "title": "Q",
            "activity": setup["quiz"].pk,
            **body,
        }
        assert add(client, s, **data).status_code == status
        assert not s.materials.exists()

    def test_a_reading_or_another_courses_quiz_is_refused(self, setup, client, make_role_user):
        s = session_for(setup)
        client.force_login(setup["admin"])
        reading = add(
            client, s, when="after", kind="activity", title="R", activity=setup["reads"][0].pk
        )
        assert reading.status_code == 400 and "quiz" in reading.json()["detail"]
        other = course_with(make_role_user, title="Other")
        foreign = add(
            client, s, when="after", kind="activity", title="Q", activity=other["quiz"].pk
        )
        assert foreign.status_code == 400 and "course" in foreign.json()["detail"]
        assert not s.materials.exists()

    def test_the_same_one_twice_is_refused(self, linked, setup, client):
        again = add(
            client, linked, when="after", kind="activity", title="Again", activity=setup["quiz"].pk
        )
        assert again.status_code == 400
        assert linked.materials.count() == 1

    def test_a_later_versions_copy_is_stored_as_its_first_copy(self, setup, client):
        draft = catalog.get_or_create_draft(setup["course"])
        draft.publish(setup["admin"])
        copy = Activity.objects.get(content_node__course_version=draft, title="Quiz B")
        s = session_for(setup)
        client.force_login(setup["admin"])
        assert (
            add(client, s, when="after", kind="activity", title="Q", activity=copy.pk).status_code
            == 201
        )
        assert s.materials.get().activity_id == setup["quiz"].pk

    def test_external_link_description(self, setup, client):
        s = session_for(setup)
        client.force_login(setup["admin"])
        url = "https://docs.google.com/forms/x"
        too_long = add(
            client, s, when="after", kind="link", title="Form", url=url, description="x" * 501
        )
        assert too_long.status_code == 400
        ok = add(
            client, s, when="after", kind="link", title="Form", url=url, description="Feedback"
        )
        assert ok.json()["after"][0]["description"] == "Feedback"
        m = s.materials.get()
        changed = client.patch(
            reverse("console_api:live-material", args=[s.pk, m.pk]),
            {"description": "Two minutes"},
            content_type="application/json",
        )
        assert changed.json()["after"][0]["description"] == "Two minutes"

    def test_what_can_be_linked_with_what_already_decides_timing(self, setup, client):
        s = session_for(setup)
        rated = mentor_rated(setup["lessons"][0])
        QuizVisibility.objects.create(quiz=setup["quiz"], mode=QuizVisibility.Mode.MANUAL)
        client.force_login(setup["admin"])
        add(client, s, when="after", kind="activity", title="T", activity=rated.pk)
        # The rated task was added to the published version after it was published: not listed.
        got = client.get(reverse("console_api:live-linkable", args=[s.pk])).json()
        assert got["version"] == 1
        quiz = next(a for a in got["activities"] if a["id"] == setup["quiz"].pk)
        assert quiz == {
            "id": setup["quiz"].pk,
            "title": "Quiz B",
            "type": "mcq",
            "module": "Module B",
            "lesson": "Lesson B",
            "timing": None,
            "hidden": "manual",
            "linked": False,
        }
        assert all(a["type"] in ("mcq", "manual_sim") for a in got["activities"])


class TestWhatLearnersSee:
    def test_a_locked_lesson_shows_the_link_with_the_course_pages_reason(self, linked, setup):
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "locked"
        assert item["lock"]["blocked_by_title"] == "Lesson A"
        assert item["activity_id"] == setup["quiz"].pk
        assert item["lesson_id"] == setup["lessons"][1].pk

    def test_an_untimed_quiz_is_open_as_soon_as_its_lesson_is(self, linked, setup):
        LessonCompletion.objects.create(
            user=setup["learner"], node=setup["lessons"][0], completed_at=timezone.now()
        )
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "open" and "lock" not in item

    def test_a_scheduled_quiz_says_when_it_opens_and_closes(self, linked, setup):
        LessonCompletion.objects.create(
            user=setup["learner"], node=setup["lessons"][0], completed_at=timezone.now()
        )
        quiz = setup["quiz"]
        quiz.config = {**quiz.config, "opens_at": (timezone.now() + timedelta(days=1)).isoformat()}
        quiz.save()
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "not_open" and item["opens_at"]
        quiz.config = {
            **quiz.config,
            "opens_at": (timezone.now() - timedelta(days=2)).isoformat(),
            "closes_at": (timezone.now() - timedelta(days=1)).isoformat(),
        }
        quiz.save()
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "closed" and item["closes_at"]

    def test_hidden_quiz_or_module_off_leaves_the_link_out(self, linked, setup):
        QuizVisibility.objects.create(quiz=setup["quiz"], mode=QuizVisibility.Mode.MANUAL)
        assert after_of(setup["learner"], setup["version"]) == []
        QuizVisibility.objects.all().delete()
        ModuleExclusion.objects.create(enrollment=setup["lea"], node=setup["mods"][1])
        assert after_of(setup["learner"], setup["version"]) == []

    def test_paused_after_they_tried_it_is_results_only(self, linked, setup):
        LessonCompletion.objects.create(
            user=setup["learner"], node=setup["lessons"][0], completed_at=timezone.now()
        )
        QuizVisibility.objects.create(quiz=setup["quiz"], mode=QuizVisibility.Mode.MANUAL)
        ActivityProgress.objects.create(
            user=setup["learner"],
            activity=setup["quiz"],
            started_at=timezone.now(),
            run_started_at=timezone.now(),
        )
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "results_only"

    def test_a_held_module_is_read_only(self, linked, setup, monkeypatch):
        from apps.enrollment import rules
        from apps.enrollment.models import GroupModuleSetting, Program

        # Held needs a group switch-off on the course (`rules.held_module_ids`); the open ticket
        # that makes it held is faked.
        GroupModuleSetting.objects.create(
            program=Program.objects.create(name="Elsewhere"),
            module=setup["mods"][1],
            available=False,
        )
        monkeypatch.setattr(
            rules, "held_module_ids", lambda user, version: frozenset({setup["mods"][1].pk})
        )
        (item,) = after_of(setup["learner"], setup["version"])
        assert item["state"] == "read_only"

    def test_each_version_links_to_its_own_copy_and_a_missing_copy_is_left_out(self, linked, setup):
        draft = catalog.get_or_create_draft(setup["course"])
        draft.publish(setup["admin"])
        copy = Activity.objects.get(content_node__course_version=draft, title="Quiz B")
        setup["oth"].delete()  # `other` moves to the new version
        pin(setup["other"], draft)
        (old,) = after_of(setup["learner"], setup["version"])
        (new,) = after_of(setup["other"], draft)
        assert old["activity_id"] == setup["quiz"].pk and new["activity_id"] == copy.pk
        # A third version without the quiz: its learners don't get the link at all.
        third = catalog.get_or_create_draft(setup["course"])
        catalog.delete_activity(
            Activity.objects.get(content_node__course_version=third, title="Quiz B")
        )
        third.publish(setup["admin"])
        from apps.enrollment.models import Enrollment

        Enrollment.objects.filter(user=setup["other"]).update(version=third)
        assert after_of(setup["other"], third) == []
        assert linked.materials.count() == 1  # the link itself is untouched

    def test_links_keep_the_admins_order_among_the_others(self, linked, setup, client):
        add(client, linked, when="after", kind="link", title="Form", url="https://x.example")
        LessonCompletion.objects.create(
            user=setup["learner"], node=setup["lessons"][0], completed_at=timezone.now()
        )
        assert [m["title"] for m in after_of(setup["learner"], setup["version"])] == [
            "Quiz B",
            "Form",
        ]

    def test_other_learner_endpoints_leave_activity_links_out(self, linked, setup, client):
        client.force_login(setup["learner"])
        got = client.get(reverse("live_api:session", args=[linked.pk]))
        assert got.status_code == 200 and got.json()["after"] == []


class TestLockOrder:
    def test_adding_an_activity_link_takes_the_course_then_the_session(self, setup):
        from django.db import transaction
        from django.test import RequestFactory

        from apps import lockorder
        from apps.live import services as live

        s = session_for(setup)
        request = RequestFactory().post("/")
        request.user = setup["admin"]
        with transaction.atomic():
            live.add_material(
                request,
                s.pk,
                {"when": "after", "kind": "activity", "title": "Q", "activity": setup["quiz"].pk},
            )
            assert lockorder.held()[:2] == [lockorder.COURSE, lockorder.LIVE_SESSION]


class TestStudioDeletes:
    def draft_link(self, setup, client):
        """A quiz added in a new draft (never published) and linked: the only kind of activity
        a link can point at that Studio can delete."""
        draft = catalog.get_or_create_draft(setup["course"])
        lesson = draft.root_node.children.order_by("order").first().children.first()
        fresh = Activity.objects.create(
            content_node=lesson, activity_type="mcq", title="Draft quiz", config={"questions": []}
        )
        s = session_for(setup)
        client.force_login(setup["admin"])
        assert (
            add(
                client, s, when="after", kind="activity", title="Draft quiz", activity=fresh.pk
            ).status_code
            == 201
        )
        return draft, lesson, fresh, s

    def test_deleting_the_activity_removes_its_link_with_an_audit_row(self, setup, client):
        _draft, _lesson, fresh, s = self.draft_link(setup, client)
        client.force_login(setup["author"])
        gone = client.delete(reverse("authoring_api:activity", args=[fresh.pk]))
        assert gone.status_code == 204
        assert not s.materials.exists()
        row = AuditLog.objects.get(action="live.material_removed")
        assert row.changes["reason"] == "activity deleted in Studio"
        assert row.changes["activity"] == fresh.pk and row.changes["batch"]
        assert row.actor == setup["author"]

    def test_deleting_its_lesson_does_the_same(self, setup, client):
        _draft, lesson, _fresh, s = self.draft_link(setup, client)
        catalog.delete_node(lesson)
        assert not s.materials.exists()
        assert AuditLog.objects.filter(action="live.material_removed").count() == 1

    def test_a_failed_delete_keeps_the_link_the_audit_and_the_activity(
        self, setup, client, monkeypatch
    ):
        _draft, _lesson, fresh, s = self.draft_link(setup, client)
        fresh_id = fresh.pk

        def boom(*a, **k):
            raise RuntimeError("disk full")

        monkeypatch.setattr(catalog, "_place", boom)
        with pytest.raises(RuntimeError):
            catalog.delete_activity(fresh)
        assert s.materials.count() == 1
        assert Activity.objects.filter(pk=fresh_id).exists()
        assert not AuditLog.objects.filter(action="live.material_removed").exists()

    def test_something_a_later_copy_leads_back_to_is_never_deleted(self, setup, client):
        # Built directly: services never copy from a draft, so only a broken path could do this.
        draft = catalog.get_or_create_draft(setup["course"])
        lesson = draft.root_node.children.order_by("order").first().children.first()
        fresh = Activity.objects.create(
            content_node=lesson, activity_type="mcq", title="Q", config={"questions": []}
        )
        Activity.objects.create(
            content_node=setup["lessons"][0],
            activity_type="mcq",
            title="Copy",
            origin=fresh,
            config={},
        )
        client.force_login(setup["author"])
        refused = client.delete(reverse("authoring_api:activity", args=[fresh.pk]))
        assert refused.status_code == 409
        assert Activity.objects.filter(pk=fresh.pk).exists()
        node_refused = client.delete(reverse("authoring_api:node", args=[lesson.pk]))
        assert node_refused.status_code == 409
        assert Activity.objects.filter(pk=fresh.pk).exists()


class TestDumpAndRestore:
    def test_dump_rollback_restore_and_again(self, linked, setup, tmp_path, capsys):
        from django.core.management import call_command

        call_command("dump_session_links")
        dumped = capsys.readouterr().out
        data = json.loads(dumped)
        assert data["links"][0]["activity"] == setup["quiz"].pk
        path = tmp_path / "links.json"
        path.write_text(dumped)
        # What the backward step does to them.
        SessionMaterial.objects.filter(kind="activity").delete()
        call_command("restore_session_links", str(path))
        assert "Restored 1; already there 0; skipped 0." in capsys.readouterr().out
        m = linked.materials.get()
        assert (m.activity_id, m.title, m.when) == (setup["quiz"].pk, "Quiz B", "after")
        row = AuditLog.objects.get(action="live.material_restored")
        assert row.changes["batch"] and row.changes["activity"] == setup["quiz"].pk
        call_command("restore_session_links", str(path))  # twice: nothing more
        assert "Restored 0; already there 1; skipped 0." in capsys.readouterr().out
        assert linked.materials.count() == 1

    def test_link_descriptions_come_back_and_one_typed_since_is_kept(
        self, linked, tmp_path, capsys
    ):
        from django.core.management import call_command

        notes = SessionMaterial.objects.create(
            session=linked,
            when="before",
            kind="link",
            title="Notes",
            url="https://n.example",
            description="Read before the call",
        )
        other = SessionMaterial.objects.create(
            session=linked,
            when="before",
            kind="link",
            title="Slides",
            url="https://s.example",
            description="Old slides",
        )
        call_command("dump_session_links")
        dumped = capsys.readouterr().out
        assert {d["material"] for d in json.loads(dumped)["descriptions"]} == {notes.pk, other.pk}
        path = tmp_path / "links.json"
        path.write_text(dumped)
        # The rollback: activity links deleted, descriptions gone; then one typed again.
        SessionMaterial.objects.filter(kind="activity").delete()
        SessionMaterial.objects.filter(kind="link").update(description="")
        SessionMaterial.objects.filter(pk=other.pk).update(description="New slides")

        call_command("restore_session_links", str(path))
        out = capsys.readouterr().out
        assert "Link descriptions: restored 1; already there 0." in out
        assert "different description now (kept)" in out
        notes.refresh_from_db()
        other.refresh_from_db()
        assert notes.description == "Read before the call"
        assert other.description == "New slides"
        row = AuditLog.objects.get(action="live.material_restored", changes__material=notes.pk)
        assert row.changes["description"] == "Read before the call" and row.changes["batch"]

        call_command("restore_session_links", str(path))  # twice: nothing more
        assert "Link descriptions: restored 0; already there 1." in capsys.readouterr().out

    def test_an_older_dump_without_descriptions_still_restores(
        self, linked, setup, tmp_path, capsys
    ):
        from django.core.management import call_command

        call_command("dump_session_links")
        data = json.loads(capsys.readouterr().out)
        old = {"format": "session-links/1", "links": data["links"]}
        path = tmp_path / "links.json"
        path.write_text(json.dumps(old))
        SessionMaterial.objects.filter(kind="activity").delete()
        call_command("restore_session_links", str(path))
        assert "Restored 1; already there 0; skipped 0." in capsys.readouterr().out

    def test_a_missing_session_or_activity_is_skipped_and_listed(
        self, linked, setup, tmp_path, capsys
    ):
        from django.core.management import call_command

        call_command("dump_session_links")
        data = json.loads(capsys.readouterr().out)
        data["links"].append({**data["links"][0], "session": 999999, "title": "Gone session"})
        data["links"].append({**data["links"][0], "activity": 999999, "title": "Gone quiz"})
        path = tmp_path / "links.json"
        path.write_text(json.dumps(data))
        SessionMaterial.objects.filter(kind="activity").delete()
        call_command("restore_session_links", str(path))
        out = capsys.readouterr().out
        assert "Restored 1; already there 0; skipped 2." in out
        assert "Gone session" in out and "Gone quiz" in out
