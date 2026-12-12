"""Races between the new writers, each on its own connection (Postgres only; run with
DATABASE_URL pointing at a throwaway Postgres). Whatever order they land in, the outcome is one
of the two serial ones, and nothing deadlocks."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from django.db import connection, connections
from django.test import RequestFactory
from django.utils import timezone

from apps.accounts.models import Role
from apps.bot_sim.models import SimSession
from apps.enrollment import impact
from apps.enrollment.models import GroupModuleSetting, Program, ProgramCourse
from apps.live import services as live
from apps.live.models import LiveSession, SessionExclusion, SessionGroup
from tests.enrollment_helpers import pin
from tests.sim_helpers import approved_scenarios, sim_course

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.real_enrollment]


@pytest.fixture(autouse=True)
def _postgres():
    if "postgresql" not in connection.settings_dict["ENGINE"]:
        pytest.skip("row locking only exists on Postgres (set DATABASE_URL)")


def race(*calls):
    results: list = [None] * len(calls)
    gate = threading.Barrier(len(calls))

    def go(i):
        gate.wait()
        try:
            results[i] = calls[i]()
        except Exception as exc:  # reported to the test
            results[i] = exc
        finally:
            connections.close_all()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "a thread is stuck (deadlock?)"
    return results


@pytest.fixture
def setup(make_role_user):
    from django.core.cache import cache

    cache.clear()
    w = sim_course(make_role_user)
    approved_scenarios(3)
    program = Program.objects.create(name="L1")
    ProgramCourse.objects.create(program=program, course=w["course"], order=0)
    learner = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    row = pin(learner, w["version"], program=program)
    module = w["activity"].content_node.parent
    return {**w, "row": row, "learner": learner, "program": program, "module": module}


class TestTicketStartAgainstAGroupChange:
    @pytest.mark.parametrize("attempt", range(5))
    def test_exactly_one_of_them_wins(self, setup, attempt):
        from apps.bot_sim import services as sims

        ids = [setup["module"].pk]
        token = impact.change_group_modules(setup["course"], setup["program"], ids, None, None)[
            "preview"
        ]["impact_token"]
        started, changed = race(
            lambda: sims.start(setup["learner"], setup["activity"].pk),
            lambda: impact.change_group_modules(
                setup["course"], setup["program"], ids, token, None
            ),
        )
        ticket = SimSession.objects.filter(user=setup["learner"]).exists()
        saved = GroupModuleSetting.objects.filter(available=False).exists()
        if isinstance(changed, impact.Stale):  # the ticket came first: the preview was old
            assert ticket and not saved, (started, changed)
            assert [r["email"] for r in changed.preview["held"]] == ["lea@e.com"]
        else:  # the change came first: the start was refused, no ticket
            assert isinstance(changed, dict), (started, changed)
            assert saved and not ticket, (started, changed)
            assert isinstance(started, Exception), started


class TestSessionWriters:
    @pytest.fixture
    def session(self, setup, make_role_user):
        other = Program.objects.create(name="L2")
        ProgramCourse.objects.create(program=other, course=setup["course"], order=1)
        admin = make_role_user(Role.Name.ADMIN, username="root", email="root@e.com")
        now = timezone.now()
        s = LiveSession.objects.create(
            course=setup["course"],
            title="Live",
            starts_at=now + timedelta(days=1),
            ends_at=now + timedelta(days=1, hours=1),
        )
        request = RequestFactory().post("/")
        request.user = admin
        return {**setup, "session": s, "other": other, "request": request}

    @pytest.mark.parametrize("attempt", range(3))
    def test_group_change_switch_off_and_delete_never_deadlock(self, session, attempt):
        s, r = session["session"], session["request"]
        token = live.change_groups(r, s.pk, [session["other"].pk], None)["preview"]["impact_token"]
        grouped, switched, deleted = race(
            lambda: live.change_groups(r, s.pk, [session["other"].pk], token),
            lambda: live.set_switched_off(r, session["row"].pk, [s.pk]),
            lambda: live.delete_session(r, s.pk),
        )
        assert not LiveSession.objects.filter(pk=s.pk).exists(), deleted
        assert not SessionGroup.objects.exists() and not SessionExclusion.objects.exists()
        # Each of the others either landed before the delete, or saw it gone / its preview old.
        for result in (grouped, switched):
            assert not isinstance(result, Exception) or type(result).__name__ in (
                "LiveError",
                "Stale",
                "Http404",
                "DoesNotExist",
            ), result

    def test_group_change_against_switch_off(self, session):
        s, r = session["session"], session["request"]
        token = live.change_groups(r, s.pk, [session["other"].pk], None)["preview"]["impact_token"]
        grouped, switched = race(
            lambda: live.change_groups(r, s.pk, [session["other"].pk], token),
            lambda: live.set_switched_off(r, session["row"].pk, [s.pk]),
        )
        assert not isinstance(switched, Exception), switched
        assert SessionExclusion.objects.filter(session=s).count() == 1
        if isinstance(grouped, Exception):  # the switch-off came first: her row changed
            assert type(grouped).__name__ == "Stale", grouped
            assert not SessionGroup.objects.exists()
        else:
            assert list(SessionGroup.objects.values_list("program_id", flat=True)) == [
                session["other"].pk
            ]


class TestStudioDeleteAgainstAddingALink:
    """Studio deleting an activity (course lock, then its sessions) while an admin links it to a
    session (course lock, then the session): one after the other, never a link to nothing."""

    @pytest.fixture
    def draft_quiz(self, setup, make_role_user):
        from apps.catalog import services as catalog
        from apps.catalog.models import Activity

        admin = make_role_user(Role.Name.ADMIN, username="root", email="root@e.com")
        draft = catalog.get_or_create_draft(setup["course"])
        lesson = draft.root_node.children.order_by("order").first().children.first()
        quiz = Activity.objects.create(
            content_node=lesson, activity_type="mcq", title="Draft quiz", config={"questions": []}
        )
        now = timezone.now()
        s = LiveSession.objects.create(
            course=setup["course"], title="Live", starts_at=now, ends_at=now + timedelta(hours=1)
        )
        request = RequestFactory().post("/")
        request.user = admin
        return {"quiz": quiz, "session": s, "request": request}

    @pytest.mark.parametrize("attempt", range(3))
    def test_never_a_link_to_a_deleted_activity(self, draft_quiz, attempt):
        from apps.audit.models import AuditLog
        from apps.catalog import services as catalog
        from apps.catalog.models import Activity
        from apps.live.errors import LiveError
        from apps.live.models import SessionMaterial

        quiz, s, r = draft_quiz["quiz"], draft_quiz["session"], draft_quiz["request"]
        quiz_id = quiz.pk
        added, deleted = race(
            lambda: live.add_material(
                r, s.pk, {"when": "after", "kind": "activity", "title": "Q", "activity": quiz_id}
            ),
            lambda: catalog.delete_activity(Activity.objects.get(pk=quiz_id)),
        )
        assert deleted is None, deleted
        assert not Activity.objects.filter(pk=quiz_id).exists()
        assert not SessionMaterial.objects.filter(session=s).exists()
        removed = AuditLog.objects.filter(action="live.material_removed").count()
        if isinstance(added, LiveError):  # the delete went first: nothing to link to
            assert added.status_code == 404 and removed == 0
        else:  # the link went first, and the delete removed it with its audit row
            assert isinstance(added, SessionMaterial) and removed == 1
