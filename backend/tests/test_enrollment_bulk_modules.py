"""Module access for several people on one course at once (Enrollments → tick rows → Modules).

* Enable writes Always on and Disable writes Always off, only on the modules changed: every other
  own setting and every group setting stays exactly as it was (compared row by row).
* All or nothing: a ticket open in a module being switched off, a withdrawn row, a module missing
  from someone's version, a stale preview or any failure part way saves nothing, audit included.
* Each person goes through the one-person rules; the preview is confirmed with its token.
"""

from __future__ import annotations

import json
from unittest import mock

import pytest
from django.urls import reverse

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.bot_sim.models import SimSession
from apps.catalog import services as catalog
from apps.catalog.models import ContentNode
from apps.enrollment import impact, modules, rules
from apps.enrollment.errors import Conflict, EnrollmentError
from apps.enrollment.models import Enrollment, GroupModuleSetting, ModuleOverride
from tests import test_enrollment_modules as _base
from tests.enrollment_helpers import course_with, pin
from tests.test_module_rules import group, set_group_off, set_own

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

world = _base.world  # three modules (A, B, C), one lesson each


def rows_of(world, make_role_user, n, program=None):
    out = []
    for i in range(n):
        u = make_role_user(Role.Name.LEARNER, username=f"b{i}", email=f"b{i}@e.com")
        row = pin(u, world["version"], program=program)
        rules.refresh([row])
        out.append(row)
    return out


def own_rows():
    return sorted(
        ModuleOverride.objects.values_list(
            "enrollment_id", "module_id", "available", "set_by_id", "set_at"
        )
    )


def group_rows():
    return sorted(GroupModuleSetting.objects.values_list("program_id", "module_id", "available"))


def bulk(rows, changes, by=None):
    """Preview, then confirm with its token."""
    ids = [r.pk for r in rows]
    first = impact.change_own_bulk(ids, changes, None, by)
    assert first["saved"] is False
    return first, impact.change_own_bulk(ids, changes, first["preview"]["impact_token"], by)


def state(row, module):
    return rules.states([row])[row.pk][module.pk]


class TestStates:
    def test_counts_on_off_own_and_what_groups_say(self, world, make_role_user):
        program = group(world)
        GroupModuleSetting.objects.create(program=program, module=world["mods"][1], available=False)
        rows = rows_of(world, make_role_user, 4, program=program)
        rows.append(pin(world["learner"], world["version"]))  # no group
        ModuleOverride.objects.create(enrollment=rows[0], module=world["mods"][1], available=True)
        ModuleOverride.objects.create(enrollment=rows[1], module=world["mods"][2], available=False)
        rules.refresh(rows)
        found = impact.bulk_module_states([r.pk for r in rows])
        by_title = {m["title"]: m for m in found["modules"]}
        a, b, c = (by_title[f"Module {x}"] for x in "ABC")
        assert a["status"] == "enabled" and a["on"] == 5
        # B: the group says off for 3 of them (one has their own Always on), the outsider gets it.
        assert b["status"] == "mixed" and (b["on"], b["off"], b["own_on"]) == (2, 3, 1)
        assert b["group_off"] == [{"group": "L1", "people": 3}]
        assert c["status"] == "mixed" and (c["off"], c["own_off"]) == (1, 1)
        assert found["people"] == 5

    def test_a_module_missing_from_some_versions_is_shown_and_cant_be_changed(
        self, world, make_role_user
    ):
        draft = catalog.get_or_create_draft(world["course"])
        new_module = catalog.add_node(draft.root_node, title="Module D")
        catalog.add_node(new_module, title="Lesson D")
        draft.publish(world["admin"])
        old = rows_of(world, make_role_user, 3)
        newer = pin(world["learner"], draft)
        rules.refresh([newer])
        found = impact.bulk_module_states([r.pk for r in [*old, newer]])
        d = next(m for m in found["modules"] if m["title"] == "Module D")
        assert d["missing"] == 3 and d["missing_in"] == [{"version": 1, "people": 3}]
        with pytest.raises(EnrollmentError, match="isn’t in version 1 for 3 of them"):
            impact.change_own_bulk(
                [r.pk for r in [*old, newer]], {str(new_module.pk): "off"}, None, None
            )
        # A module every version has can be changed, for each person on their own copy.
        _, done = bulk([*old, newer], {str(world["mods"][1].pk): "off"})
        assert done["saved"]
        assert all(state(r, world["mods"][1]) == "off" for r in old)
        their_copy = ContentNode.objects.get(course_version=draft, origin=world["mods"][1])
        assert rules.states([newer])[newer.pk][their_copy.pk] == "off"


class TestEnableAndDisable:
    def test_enable_for_thirty_writes_always_on_and_touches_nothing_else(
        self, world, make_role_user
    ):
        program = group(world)
        GroupModuleSetting.objects.create(program=program, module=world["mods"][1], available=False)
        GroupModuleSetting.objects.create(program=program, module=world["mods"][2], available=False)
        rows = rows_of(world, make_role_user, 30, program=program)
        # Some own settings on other modules, and some on the module changed.
        ModuleOverride.objects.create(enrollment=rows[0], module=world["mods"][2], available=True)
        ModuleOverride.objects.create(enrollment=rows[1], module=world["mods"][0], available=False)
        ModuleOverride.objects.create(enrollment=rows[2], module=world["mods"][1], available=False)
        ModuleOverride.objects.create(enrollment=rows[3], module=world["mods"][1], available=True)
        rules.refresh(rows)
        untouched_before = [o for o in own_rows() if o[1] != world["mods"][1].pk]
        groups_before = group_rows()

        first, done = bulk(rows, {str(world["mods"][1].pk): "on"}, world["admin"])
        (entry,) = first["preview"]["modules"]
        assert entry["action"] == "on"
        assert (entry["gaining"], entry["already"]) == (29, 1)
        assert (entry["replacing_own"], entry["keeping_own"]) == (1, 1)
        assert done["saved"] and len(done["audit"]) == 29  # the one already Always on: no change

        assert all(state(r, world["mods"][1]) == "on" for r in rows)
        assert set(
            ModuleOverride.objects.filter(module=world["mods"][1]).values_list(
                "available", flat=True
            )
        ) == {True}
        assert ModuleOverride.objects.filter(module=world["mods"][1]).count() == 30
        assert [o for o in own_rows() if o[1] != world["mods"][1].pk] == untouched_before
        assert group_rows() == groups_before

    def test_no_change_leaves_each_own_setting_present_or_absent(self, world, make_role_user):
        rows = rows_of(world, make_role_user, 3)
        ModuleOverride.objects.create(enrollment=rows[0], module=world["mods"][2], available=False)
        rules.refresh(rows)
        before = own_rows()
        bulk(rows, {str(world["mods"][0].pk): "off"})
        after = own_rows()
        assert [o for o in after if o[1] == world["mods"][2].pk] == [
            o for o in before if o[1] == world["mods"][2].pk
        ]
        assert not ModuleOverride.objects.filter(
            enrollment=rows[1], module=world["mods"][2]
        ).exists()

    def test_a_later_group_change_leaves_bulk_settings_alone(self, world, make_role_user):
        program = group(world)
        rows = rows_of(world, make_role_user, 3, program=program)
        bulk(rows, {str(world["mods"][0].pk): "on"})
        set_group_off(world, program, [world["mods"][0]])
        assert all(state(r, world["mods"][0]) == "on" for r in rows)

    def test_disable_lists_who_loses_work(self, world, make_role_user):
        from django.utils import timezone

        from apps.progress.models import LessonCompletion

        rows = rows_of(world, make_role_user, 3)
        LessonCompletion.objects.create(
            user=rows[0].user, node=world["lessons"][0], completed_at=timezone.now()
        )
        first, done = bulk(rows, {str(world["mods"][0].pk): "off"})
        (entry,) = first["preview"]["modules"]
        assert (entry["losing"], entry["already"]) == (3, 0)
        assert [p["email"] for p in entry["with_work"]] == ["b0@e.com"]
        assert entry["with_work"][0]["work"]["lessons_done"] == 1
        assert all(state(r, world["mods"][0]) == "off" for r in rows)
        # The work is still there: access changes never delete it.
        assert LessonCompletion.objects.filter(user=rows[0].user).count() == 1

    def test_the_per_person_list_says_what_their_own_setting_was(self, world, make_role_user):
        rows = rows_of(world, make_role_user, 2)
        ModuleOverride.objects.create(enrollment=rows[0], module=world["mods"][0], available=False)
        rules.refresh(rows)
        first, _ = bulk(rows, {str(world["mods"][0].pk): "on"})
        people = {p["email"]: p["modules"][0] for p in first["preview"]["people"]}
        assert (people["b0@e.com"]["own_before"], people["b0@e.com"]["own_after"]) == ("off", "on")
        assert (people["b1@e.com"]["own_before"], people["b1@e.com"]["own_after"]) == (None, "on")


class TestRefusals:
    def test_people_on_two_courses_are_refused(self, world, make_role_user):
        other = course_with(make_role_user, title="Other")
        rows = rows_of(world, make_role_user, 1)
        elsewhere = pin(world["learner"], other["version"])
        with pytest.raises(EnrollmentError, match="only for one course"):
            impact.change_own_bulk(
                [rows[0].pk, elsewhere.pk], {str(world["mods"][0].pk): "on"}, None, None
            )

    def test_a_withdrawn_row_saves_nothing(self, world, make_role_user):
        rows = rows_of(world, make_role_user, 2)
        Enrollment.objects.filter(pk=rows[1].pk).update(state=Enrollment.State.WITHDRAWN)
        with pytest.raises(Conflict, match="withdrawn"):
            impact.change_own_bulk(
                [r.pk for r in rows], {str(world["mods"][0].pk): "off"}, None, None
            )
        assert not ModuleOverride.objects.exists()

    @pytest.mark.parametrize("bad", [{}, [], {"x": "on"}, {"1": "maybe"}])
    def test_bad_changes(self, world, make_role_user, bad):
        rows = rows_of(world, make_role_user, 1)
        with pytest.raises(EnrollmentError):
            impact.change_own_bulk([rows[0].pk], bad, None, None)

    @pytest.mark.parametrize(
        "meanwhile", ["own setting", "group setting", "regrouped", "another person's own"]
    )
    def test_a_change_meanwhile_makes_the_token_stale_and_saves_nothing(
        self, world, make_role_user, meanwhile
    ):
        program = group(world)
        rows = rows_of(world, make_role_user, 3, program=program)
        changes = {str(world["mods"][0].pk): "off"}
        token = impact.change_own_bulk([r.pk for r in rows], changes, None, None)["preview"][
            "impact_token"
        ]
        if meanwhile == "own setting":
            set_own(rows[0], {str(world["mods"][0].pk): "on"})
        elif meanwhile == "group setting":
            set_group_off(world, program, [world["mods"][0]])
        elif meanwhile == "regrouped":
            Enrollment.objects.filter(pk=rows[1].pk).update(program=None)
        else:
            set_own(rows[2], {str(world["mods"][2].pk): "off"})
        before = own_rows()
        with pytest.raises(impact.Stale) as stale:
            impact.change_own_bulk([r.pk for r in rows], changes, token, None)
        assert stale.value.preview["impact_token"] != token
        assert own_rows() == before

    def test_a_replayed_token_is_stale_after_the_change(self, world, make_role_user):
        rows = rows_of(world, make_role_user, 2)
        changes = {str(world["mods"][0].pk): "off"}
        first, done = bulk(rows, changes)
        assert done["saved"]
        with pytest.raises(impact.Stale):
            impact.change_own_bulk(
                [r.pk for r in rows], changes, first["preview"]["impact_token"], None
            )


class TestTickets:
    @pytest.fixture
    def ticket(self, make_role_user, client):
        from django.core.cache import cache

        from tests.sim_helpers import approved_scenarios, sim_course

        cache.clear()
        w = sim_course(make_role_user)
        approved_scenarios(3)
        lea = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
        bob = make_role_user(Role.Name.LEARNER, username="bob", email="bob@e.com")
        rows = [pin(lea, w["version"]), pin(bob, w["version"])]
        client.force_login(lea)
        started = client.post(reverse("sim_api:start", args=[w["activity"].pk]))
        assert started.status_code in (200, 201)
        return {**w, "rows": rows, "module": w["activity"].content_node.parent, "lea": lea}

    def test_a_ticket_in_a_module_being_switched_off_refuses_everything(self, ticket):
        ids = [r.pk for r in ticket["rows"]]
        changes = {str(ticket["module"].pk): "off"}
        first = impact.change_own_bulk(ids, changes, None, None)
        assert [b["email"] for b in first["preview"]["blocked"]] == ["lea@e.com"]
        with pytest.raises(Conflict, match="lea has a practice ticket open"):
            impact.change_own_bulk(ids, changes, first["preview"]["impact_token"], None)
        assert not ModuleOverride.objects.exists()

    def test_enabling_a_module_with_a_ticket_is_fine(self, ticket):
        _, done = bulk(ticket["rows"], {str(ticket["module"].pk): "on"})
        assert done["saved"] and ModuleOverride.objects.count() == 2

    def test_a_ticket_started_after_the_preview_makes_the_confirm_stale(self, ticket):
        SimSession.objects.filter(user=ticket["lea"]).update(state=SimSession.State.FINISHED)
        ids = [r.pk for r in ticket["rows"]]
        changes = {str(ticket["module"].pk): "off"}
        token = impact.change_own_bulk(ids, changes, None, None)["preview"]["impact_token"]
        SimSession.objects.filter(user=ticket["lea"]).update(state=SimSession.State.OPEN)
        with pytest.raises(impact.Stale):
            impact.change_own_bulk(ids, changes, token, None)
        assert not ModuleOverride.objects.exists()


class TestApi:
    def call(self, client, user, data=None, query=""):
        client.force_login(user)
        url = reverse("console_api:enrollment-bulk-modules")
        if data is None:
            return client.get(url + query)
        return client.post(url, json.dumps(data), content_type="application/json")

    def test_state_then_preview_then_save_with_a_batch_audit(self, client, world, make_role_user):
        rows = rows_of(world, make_role_user, 3)
        ids = [r.pk for r in rows]
        got = self.call(client, world["admin"], query="?ids=" + ",".join(map(str, ids)))
        assert got.status_code == 200 and len(got.json()["modules"]) == 3
        body = {"enrollment_ids": ids, "changes": {str(world["mods"][2].pk): "off"}}
        preview = self.call(client, world["admin"], body).json()["preview"]
        assert not ModuleOverride.objects.exists()
        saved = self.call(client, world["admin"], {**body, "impact_token": preview["impact_token"]})
        assert saved.status_code == 200 and saved.json()["changed"] == 3
        entries = list(AuditLog.objects.filter(action="module.override"))
        assert len(entries) == 3 and len({e.changes["batch"] for e in entries}) == 1
        assert entries[0].changes["before"] == {"Module C": "follows group"}
        assert entries[0].changes["after"] == {"Module C": "off"}
        # The same token again: refused, and no second set of audit rows.
        again = self.call(client, world["admin"], {**body, "impact_token": preview["impact_token"]})
        assert again.status_code == 409 and "preview" in again.json()
        assert AuditLog.objects.filter(action="module.override").count() == 3

    def test_a_failure_part_way_saves_nothing(self, client, world, make_role_user):
        rows = rows_of(world, make_role_user, 3)
        body = {
            "enrollment_ids": [r.pk for r in rows],
            "changes": {str(world["mods"][0].pk): "off"},
        }
        token = self.call(client, world["admin"], body).json()["preview"]["impact_token"]
        real = modules.write_overrides
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("boom")
            return real(*args, **kwargs)

        client.raise_request_exception = False
        with mock.patch.object(modules, "write_overrides", flaky):
            bad = self.call(client, world["admin"], {**body, "impact_token": token})
        assert bad.status_code == 500
        assert not ModuleOverride.objects.exists()
        assert not AuditLog.objects.filter(action="module.override").exists()
        assert all(state(r, world["mods"][0]) == "on" for r in rows)

    def test_cross_course_and_permission(self, client, world, make_role_user):
        other = course_with(make_role_user, title="Other")
        rows = rows_of(world, make_role_user, 1)
        elsewhere = pin(world["learner"], other["version"])
        body = {"enrollment_ids": [rows[0].pk, elsewhere.pk], "changes": {"1": "on"}}
        assert self.call(client, world["admin"], body).status_code == 400
        mentor = make_role_user(Role.Name.MENTOR, username="mia", email="mia@e.com")
        assert (
            self.call(client, mentor, {"enrollment_ids": [rows[0].pk], "changes": {}}).status_code
            == 403
        )
