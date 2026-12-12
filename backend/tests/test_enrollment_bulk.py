"""Bulk actions on the Enrollments list: mentor and start date for the selected rows, all or
nothing, through the same change as one person's, audited per row with a shared batch id."""

from datetime import date
from unittest import mock

import pytest

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.enrollment import services
from apps.enrollment.models import Enrollment
from apps.manual_sim import assignments
from tests.enrollment_helpers import course_with
from tests.test_enrollment_console import call, u

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


@pytest.fixture
def world(make_role_user):
    w = course_with(make_role_user)
    w["other_course"] = course_with(make_role_user, title="Other")["course"]
    w["people"] = [
        make_role_user(Role.Name.LEARNER, username=f"p{i}", email=f"p{i}@e.com") for i in range(4)
    ]
    w["mentor"] = make_role_user(Role.Name.MENTOR, username="mia", email="mia@e.com")
    w["trainer"] = make_role_user(Role.Name.TRAINER, username="tom", email="tom@e.com")
    w["lea"] = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    rows = [services.enroll(p, w["course"])[0] for p in w["people"][:3]]
    rows.append(services.enroll(w["people"][3], w["other_course"])[0])  # another course
    w["rows"] = rows
    return w


def mentor_of(row):
    return assignments.mentor_for(row.user, row.course)


def bulk_mentor(client, w, ids, mentor_id):
    return call(
        client,
        w["trainer"],
        "post",
        u("enrollment-bulk-mentor"),
        {"enrollment_ids": ids, "mentor_id": mentor_id},
    )


class TestBulkMentor:
    def test_sets_one_mentor_across_courses_with_a_batch_audit(self, client, world):
        ids = [r.pk for r in world["rows"]]
        done = bulk_mentor(client, world, ids, world["mentor"].pk)
        assert done.status_code == 200, done.json()
        assert all(e["mentor"]["email"] == "mia@e.com" for e in done.json()["enrollments"])
        assert all(mentor_of(r) == world["mentor"] for r in world["rows"])
        entries = list(AuditLog.objects.filter(action="enrollments.mentor"))
        assert sorted(int(e.target_id) for e in entries) == sorted(ids)
        assert len({e.changes["batch"] for e in entries}) == 1
        assert all(e.changes["to"] == "mia@e.com" for e in entries)

    def test_clearing_sends_everyone_to_the_shared_pool(self, client, world):
        ids = [r.pk for r in world["rows"][:2]]
        bulk_mentor(client, world, ids, world["mentor"].pk)
        cleared = bulk_mentor(client, world, ids, None)
        assert cleared.status_code == 200
        assert all(mentor_of(r) is None for r in world["rows"][:2])

    def test_one_who_cannot_have_that_mentor_means_nothing_changes(self, client, world):
        # A learner can't mentor anyone: the same refusal as for one person.
        ids = [r.pk for r in world["rows"]]
        bad = bulk_mentor(client, world, ids, world["lea"].pk)
        assert bad.status_code == 400 and bad.json()["detail"].startswith("Nothing was changed.")
        assert all(mentor_of(r) is None for r in world["rows"])
        assert not AuditLog.objects.filter(action="enrollments.mentor").exists()

    def test_a_withdrawn_row_means_nothing_changes(self, client, world):
        services.withdraw(world["rows"][1], "Left")
        bad = bulk_mentor(client, world, [r.pk for r in world["rows"]], world["mentor"].pk)
        assert bad.status_code == 409 and "withdrawn" in bad.json()["detail"]
        assert mentor_of(world["rows"][0]) is None
        assert not AuditLog.objects.filter(action="enrollments.mentor").exists()

    def test_a_failure_part_way_saves_nothing(self, client, world):
        real = services.change_mentor
        calls = []

        def flaky(row, mentor, *, by=None):
            calls.append(row.pk)
            if len(calls) == 3:
                raise RuntimeError("boom")
            return real(row, mentor, by=by)

        client.raise_request_exception = False
        with mock.patch.object(services, "change_mentor", flaky):
            bad = bulk_mentor(client, world, [r.pk for r in world["rows"]], world["mentor"].pk)
        assert bad.status_code == 500
        assert all(mentor_of(r) is None for r in world["rows"])
        assert not AuditLog.objects.filter(action="enrollments.mentor").exists()

    @pytest.mark.parametrize(
        "ids, message",
        [
            ([], "Choose at least one"),
            ("1", "Choose at least one"),
            ([True], "Choose at least one"),
            (list(range(1, 102)), "at most 100"),
        ],
    )
    def test_bad_lists_are_refused(self, client, world, ids, message):
        bad = bulk_mentor(client, world, ids, world["mentor"].pk)
        assert bad.status_code == 400 and message in bad.json()["detail"]

    def test_a_repeated_row_is_refused(self, client, world):
        pk = world["rows"][0].pk
        bad = bulk_mentor(client, world, [pk, pk], world["mentor"].pk)
        assert bad.status_code == 400 and "twice" in bad.json()["detail"]

    def test_unknown_rows_are_404(self, client, world):
        bad = bulk_mentor(client, world, [world["rows"][0].pk, 99999], world["mentor"].pk)
        assert bad.status_code == 404

    def test_needs_the_manage_enrollments_permission(self, client, world):
        refused = call(
            client,
            world["mentor"],
            "post",
            u("enrollment-bulk-mentor"),
            {"enrollment_ids": [world["rows"][0].pk], "mentor_id": None},
        )
        assert refused.status_code == 403


class TestBulkStartDate:
    def start(self, client, w, ids, day="2026-12-14"):
        return call(
            client,
            w["trainer"],
            "post",
            u("enrollment-start-dates"),
            {"enrollment_ids": ids, "starts_on": day},
        )

    def test_selected_rows_across_courses_get_the_day_with_a_batch_audit(self, client, world):
        ids = [r.pk for r in world["rows"]]
        done = self.start(client, world, ids)
        assert done.status_code == 200
        assert set(Enrollment.objects.filter(pk__in=ids).values_list("starts_on", flat=True)) == {
            date(2026, 12, 14)
        }
        entries = list(AuditLog.objects.filter(action="enrollments.start_date"))
        assert len(entries) == 4 and len({e.changes["batch"] for e in entries}) == 1

    def test_one_person_has_no_batch_id(self, client, world):
        row = world["rows"][0]
        call(
            client,
            world["trainer"],
            "post",
            u("enrollment-start-date", row.pk),
            {"starts_on": "2026-12-14"},
        )
        entry = AuditLog.objects.get(action="enrollments.start_date")
        assert "batch" not in entry.changes

    def test_the_change_and_its_audit_are_saved_together(self, client, world):
        ids = [r.pk for r in world["rows"]]
        before = dict(Enrollment.objects.filter(pk__in=ids).values_list("pk", "starts_on"))
        client.raise_request_exception = False
        with mock.patch("apps.audit.services.record", side_effect=RuntimeError("audit down")):
            bad = self.start(client, world, ids, day="2027-01-04")
        assert bad.status_code == 500
        after = dict(Enrollment.objects.filter(pk__in=ids).values_list("pk", "starts_on"))
        assert after == before


class TestBulkMentorWithOpenWork:
    def test_waiting_work_moves_to_the_new_mentor_and_rated_work_stays(self, client, world):
        from apps.catalog.models import Activity, ContentNode
        from apps.manual_sim import services as manual_sim
        from apps.manual_sim.models import SimSubmission
        from tests.manual_sim_helpers import good_config

        lesson = ContentNode.objects.get(course_version=world["version"], title="First")
        task = Activity.objects.create(
            content_node=lesson, activity_type="manual_sim", title="Task", config=good_config()
        )
        waiting = manual_sim.submit(world["people"][0], task.pk, "My reply.")
        # Already rated (as a mentor would leave it): bulk must not move it.
        done = manual_sim.submit(world["people"][1], task.pk, "Mine.")
        SimSubmission.objects.filter(pk=done.pk).update(state=SimSubmission.State.RATED)
        assert waiting.assigned_mentor_id is None  # in the pool: no mentor yet

        ids = [r.pk for r in world["rows"][:2]]
        response = bulk_mentor(client, world, ids, world["mentor"].pk)
        assert response.status_code == 200, response.json()
        waiting.refresh_from_db()
        assert waiting.assigned_mentor == world["mentor"]
        assert waiting.state == SimSubmission.State.SUBMITTED
        rated = SimSubmission.objects.get(pk=done.pk)
        assert rated.assigned_mentor_id is None and rated.state == SimSubmission.State.RATED
