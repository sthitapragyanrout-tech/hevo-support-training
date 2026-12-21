"""Bulk "Move to newest", taking people out of a group, and deleting a group that is empty."""

from __future__ import annotations

import json

import pytest
from django.urls import reverse

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.enrollment import services
from apps.enrollment.models import Enrollment, GroupModuleSetting, Program
from tests.enrollment_helpers import course_with, publish_next

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


@pytest.fixture
def world(make_role_user):
    w = course_with(make_role_user)
    w["people"] = [
        make_role_user(Role.Name.LEARNER, username=f"p{i}", email=f"p{i}@e.com") for i in range(3)
    ]
    w["program"] = services.save_program(
        None,
        name="Support",
        description="",
        starts_on=None,
        ends_on=None,
        courses=[(w["course"].pk, True)],
        by=w["admin"],
    )
    return w


def u(name, *args):
    return reverse(f"console_api:{name}", args=args)


def post(client, url, data):
    return client.post(url, json.dumps(data), content_type="application/json")


def enroll_all(w):
    rows = []
    for user in w["people"]:
        row, _ = services.enroll(user, w["course"], program=w["program"])
        rows.append(row)
    return rows


class TestBulkMove:
    def test_preview_changes_nothing_then_confirm_moves_everyone_on_any_older_version(
        self, client, world
    ):
        rows = enroll_all(world)
        v2 = publish_next(world)
        v3 = publish_next(world)
        client.force_login(world["admin"])
        ids = [r.pk for r in rows]
        shown = post(client, u("enrollment-bulk-move"), {"enrollment_ids": ids}).json()
        assert [p["can_apply"] for p in shown["people"]] == [True] * 3
        assert {p["to_version_id"] for p in shown["people"]} == {v3.pk}
        assert not Enrollment.objects.filter(version=v3).exists()
        targets = {str(p["id"]): p["to_version_id"] for p in shown["people"]}
        done = post(client, u("enrollment-bulk-move"), {"enrollment_ids": ids, "targets": targets})
        assert done.status_code == 200, done.content
        assert done.json()["moved"] == 3 and done.json()["skipped"] == []
        assert Enrollment.objects.filter(version=v3).count() == 3
        assert v2.pk != v3.pk
        assert AuditLog.objects.filter(action="enrollments.migrate").count() == 3

    def test_someone_already_on_the_newest_is_skipped_not_an_error(self, client, world):
        rows = enroll_all(world)
        publish_next(world)
        client.force_login(world["admin"])
        first = post(client, u("enrollment-bulk-move"), {"enrollment_ids": [rows[0].pk]}).json()
        targets = {str(p["id"]): p["to_version_id"] for p in first["people"]}
        post(
            client, u("enrollment-bulk-move"), {"enrollment_ids": [rows[0].pk], "targets": targets}
        )
        ids = [r.pk for r in rows]
        shown = post(client, u("enrollment-bulk-move"), {"enrollment_ids": ids}).json()
        flags = {p["id"]: p["can_apply"] for p in shown["people"]}
        assert flags == {rows[0].pk: False, rows[1].pk: True, rows[2].pk: True}
        targets = {str(p["id"]): p["to_version_id"] for p in shown["people"]}
        done = post(client, u("enrollment-bulk-move"), {"enrollment_ids": ids, "targets": targets})
        body = done.json()
        assert body["moved"] == 2
        assert [s["id"] for s in body["skipped"]] == [rows[0].pk]

    def test_a_version_published_after_the_preview_is_not_moved_to_silently(self, client, world):
        rows = enroll_all(world)[:1]
        publish_next(world)
        client.force_login(world["admin"])
        shown = post(client, u("enrollment-bulk-move"), {"enrollment_ids": [rows[0].pk]}).json()
        targets = {str(p["id"]): p["to_version_id"] for p in shown["people"]}
        publish_next(world)
        done = post(
            client, u("enrollment-bulk-move"), {"enrollment_ids": [rows[0].pk], "targets": targets}
        ).json()
        assert done["moved"] == 0 and len(done["skipped"]) == 1
        rows[0].refresh_from_db()
        assert rows[0].version.version == 1


class TestRemoveMembers:
    def test_removing_keeps_the_enrollment_and_clears_the_group(self, client, world):
        rows = enroll_all(world)
        client.force_login(world["admin"])
        found = client.get(u("program-members", world["program"].pk)).json()["results"]
        assert len(found) == 3
        gone = world["people"][0].pk
        r = post(client, u("program-members", world["program"].pk), {"user_ids": [gone]})
        assert r.status_code == 200, r.content
        rows[0].refresh_from_db()
        assert rows[0].program_id is None and rows[0].state == Enrollment.State.ACTIVE
        assert r.json()["program"]["members"] == 2
        assert AuditLog.objects.get(action="programs.remove_members").changes["people"] == 1

    def test_removing_and_withdrawing_does_both(self, client, world):
        rows = enroll_all(world)
        client.force_login(world["admin"])
        ids = [p.pk for p in world["people"][:2]]
        r = post(
            client, u("program-members", world["program"].pk), {"user_ids": ids, "withdraw": True}
        )
        assert r.status_code == 200, r.content
        for row in rows[:2]:
            row.refresh_from_db()
            assert row.state == Enrollment.State.WITHDRAWN and row.program_id is None
        rows[2].refresh_from_db()
        assert rows[2].state == Enrollment.State.ACTIVE and rows[2].program_id is not None

    def test_nobody_chosen_or_not_in_the_group_is_refused(self, client, world):
        enroll_all(world)
        other = Program.objects.create(name="Other")
        client.force_login(world["admin"])
        assert post(client, u("program-members", other.pk), {"user_ids": []}).status_code == 400
        r = post(client, u("program-members", other.pk), {"user_ids": [world["people"][0].pk]})
        assert r.status_code >= 400


class TestDeleteGroup:
    def test_refused_while_anyone_is_in_it(self, client, world):
        enroll_all(world)
        client.force_login(world["admin"])
        r = client.delete(u("program", world["program"].pk))
        assert r.status_code == 409
        assert "3 people" in r.json()["detail"]
        assert Program.objects.filter(pk=world["program"].pk).exists()

    def test_deleted_once_empty_with_its_settings_and_audit(self, client, world):
        rows = enroll_all(world)
        GroupModuleSetting.objects.create(
            program=world["program"], module=world["module"], available=False
        )
        client.force_login(world["admin"])
        ids = [p.pk for p in world["people"]]
        post(client, u("program-members", world["program"].pk), {"user_ids": ids})
        r = client.delete(u("program", world["program"].pk))
        assert r.status_code == 204, r.content
        assert not Program.objects.filter(pk=world["program"].pk).exists()
        assert not GroupModuleSetting.objects.exists()
        assert Enrollment.objects.count() == len(rows)
        assert AuditLog.objects.filter(action="programs.delete").exists()

    def test_withdrawn_enrollments_do_not_block_the_delete(self, client, world):
        rows = enroll_all(world)
        for row in rows:
            services.withdraw(row, "left")
        client.force_login(world["admin"])
        r = client.delete(u("program", world["program"].pk))
        assert r.status_code == 204, r.content
        assert all(e.program_id is None for e in Enrollment.objects.all())


class TestAddingToAGroup:
    """Enrolling people on a group from the Groups page: someone already on the course joins
    the group if they were in none, and is left (and reported) if they are in another."""

    def test_each_case_is_reported_and_only_no_group_people_join(self, client, world):
        new, loose, other = world["people"]
        services.enroll(loose, world["course"])
        l2 = services.save_program(
            None,
            name="L2",
            description="",
            starts_on=None,
            ends_on=None,
            courses=[(world["course"].pk, True)],
            by=world["admin"],
        )
        services.enroll(other, world["course"], program=l2)
        client.force_login(world["admin"])
        body = {"user_ids": [new.pk, loose.pk, other.pk], "program_id": world["program"].pk}
        reply = post(client, u("enrollments"), body)
        assert reply.status_code in (200, 201), reply.content
        by_user = {r["user"]["id"]: r["courses"][0] for r in reply.json()["results"]}
        assert by_user[new.pk]["outcome"] == "enrolled" and by_user[new.pk]["group"] == ""
        assert by_user[loose.pk] == {
            "course_id": world["course"].pk,
            "outcome": "already",
            "detail": "",
            "group": "joined",
        }
        assert by_user[other.pk]["group"] == "other"
        assert "in L2; not moved" in by_user[other.pk]["detail"]
        program_of = dict(
            Enrollment.objects.filter(course=world["course"]).values_list("user_id", "program_id")
        )
        assert program_of[new.pk] == world["program"].pk
        assert program_of[loose.pk] == world["program"].pk
        assert program_of[other.pk] == l2.pk

        again = post(
            client, u("enrollments"), {"user_ids": [new.pk], "program_id": world["program"].pk}
        )
        assert again.json()["results"][0]["courses"][0]["group"] == "same"
