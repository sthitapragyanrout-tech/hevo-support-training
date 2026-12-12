"""Which modules an intern gets: their own setting, else their group's, else on
(`enrollment.rules`), with changes shown before they are made (`enrollment.impact`).

* A group's setting applies to everyone in it on that course; it never touches anyone's own
  setting; resetting an own setting puts them back on the group's.
* A group switching a module off while an intern has a practice ticket open in it keeps the
  module for them (read-only, apart from that ticket) until the ticket ends.
* Each change is previewed; confirming with a token that no longer matches saves nothing.
"""

from __future__ import annotations

import json

import pytest
from django.db.models import ProtectedError
from django.urls import reverse

from apps.accounts.models import Role
from apps.bot_sim.models import SimSession
from apps.catalog.models import ContentNode
from apps.enrollment import access, impact, modules, rules, services
from apps.enrollment.errors import Conflict
from apps.enrollment.models import (
    Enrollment,
    GroupModuleSetting,
    ModuleExclusion,
    ModuleOverride,
    Program,
    ProgramCourse,
)
from apps.progress import services as progress
from apps.progress.models import LessonCompletion
from tests import test_enrollment_modules as _base
from tests.enrollment_helpers import pin
from tests.sim_helpers import approved_scenarios, sim_course

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

world = _base.world  # the same course: three modules, one lesson each


def group(world, name="L1"):
    program = Program.objects.create(name=name)
    ProgramCourse.objects.create(program=program, course=world["course"], order=0)
    return program


def member(world, user, program):
    row = pin(user, world["version"], program=program)
    rules.refresh([row])
    return row


def off_for(row) -> set[int]:
    row.refresh_from_db()
    return set(ModuleExclusion.objects.filter(enrollment=row).values_list("node_id", flat=True))


def done_lesson(world):
    from django.utils import timezone

    LessonCompletion.objects.create(
        user=world["learner"], node=world["lessons"][0], completed_at=timezone.now()
    )


def set_group_off(world, program, nodes):
    """Preview, then confirm with its token."""
    ids = [n.pk for n in nodes]
    first = impact.change_group_modules(world["course"], program, ids, None, world["admin"])
    assert first["saved"] is False
    token = first["preview"]["impact_token"]
    return impact.change_group_modules(world["course"], program, ids, token, world["admin"])


def set_own(row, wanted, by=None):
    first = impact.change_own(row, wanted, None, by)
    return impact.change_own(row, wanted, first["preview"]["impact_token"], by)


class TestTheRule:
    @pytest.mark.parametrize("own", [None, True, False])
    @pytest.mark.parametrize("group_says", [None, True, False])
    @pytest.mark.parametrize("in_group", [True, False])
    def test_own_then_group_then_on(self, world, own, group_says, in_group):
        program = group(world)
        row = pin(world["learner"], world["version"], program=program if in_group else None)
        module = world["mods"][1]
        if group_says is not None:
            GroupModuleSetting.objects.create(program=program, module=module, available=group_says)
        if own is not None:
            ModuleOverride.objects.create(enrollment=row, module=module, available=own)
        rules.refresh([row])
        if own is not None:
            expected_on = own
        elif in_group and group_says is not None:
            expected_on = group_says
        else:
            expected_on = True
        assert (module.pk not in off_for(row)) is expected_on
        assert rules.states([row])[row.pk][module.pk] == ("on" if expected_on else "off")

    def test_a_withdrawn_enrollment_gets_nothing_and_isnt_touched(self, world):
        program = group(world)
        row = pin(world["learner"], world["version"], program=program, state="withdrawn")
        GroupModuleSetting.objects.create(program=program, module=world["mods"][0], available=False)
        assert rules.states([row]) == {}
        assert rules.refresh([row]) == {}

    def test_settings_follow_the_module_into_a_new_version(self, world):
        from apps.catalog import services as catalog

        program = group(world)
        GroupModuleSetting.objects.create(program=program, module=world["mods"][0], available=False)
        newer = catalog.get_or_create_draft(world["course"])
        copy = ContentNode.objects.get(course_version=newer, origin=world["mods"][0])
        row = pin(world["learner"], newer, program=program)
        assert rules.states([row])[row.pk][copy.pk] == "off"


class TestTheAdvancedSqlExample:
    """Advanced SQL off for L1; one L1 intern switched on for themselves."""

    def test_overrides_survive_group_changes_and_reset_follows_the_group(
        self, world, make_role_user
    ):
        l1 = group(world)
        sql = world["mods"][2]
        ann = member(world, world["learner"], l1)
        bo = member(world, world["other"], l1)
        set_group_off(world, l1, [sql])
        assert sql.pk in off_for(ann) and sql.pk in off_for(bo)
        set_own(ann, {str(sql.pk): "on"})
        assert sql.pk not in off_for(ann) and sql.pk in off_for(bo)
        overrides = list(
            ModuleOverride.objects.values_list("enrollment_id", "module_id", "available")
        )
        set_group_off(world, l1, [])  # the group gets it again
        set_group_off(world, l1, [sql])  # and loses it again
        assert (
            list(ModuleOverride.objects.values_list("enrollment_id", "module_id", "available"))
            == overrides
        )
        assert sql.pk not in off_for(ann) and sql.pk in off_for(bo)
        set_own(ann, {})  # reset: back on the group's setting
        assert not ModuleOverride.objects.exists()
        assert sql.pk in off_for(ann)


class TestPreviews:
    def test_a_group_change_lists_who_loses_what_with_their_work(self, world):
        l1 = group(world)
        ann = member(world, world["learner"], l1)
        member(world, world["other"], l1)
        ModuleOverride.objects.create(enrollment=ann, module=world["mods"][0], available=True)
        done_lesson(world)
        first = impact.change_group_modules(
            world["course"], l1, [world["mods"][0].pk], None, world["admin"]
        )
        preview = first["preview"]
        assert first["saved"] is False and not GroupModuleSetting.objects.exists()
        assert [r["email"] for r in preview["losing"]] == ["oth@e.com"]
        assert preview["keep_own_setting"] == 1

    def test_the_work_lost_is_counted(self, world):
        l1 = group(world)
        member(world, world["learner"], l1)
        done_lesson(world)
        preview = impact.change_group_modules(
            world["course"], l1, [world["mods"][0].pk], None, world["admin"]
        )["preview"]
        (row,) = preview["losing"]
        assert row["work"]["lessons_done"] == 1 and row["work"]["lessons_total"] == 1

    def test_a_stale_token_saves_nothing_and_answers_the_new_preview(self, world):
        l1 = group(world)
        member(world, world["learner"], l1)
        ids = [world["mods"][0].pk]
        token = impact.change_group_modules(world["course"], l1, ids, None, None)["preview"][
            "impact_token"
        ]
        # Someone finishes a lesson in that module meanwhile: a figure the admin saw changes.
        done_lesson(world)
        with pytest.raises(impact.Stale) as stale:
            impact.change_group_modules(world["course"], l1, ids, token, None)
        assert not GroupModuleSetting.objects.exists()
        fresh = stale.value.preview["impact_token"]
        assert impact.change_group_modules(world["course"], l1, ids, fresh, None)["saved"]

    @pytest.mark.parametrize(
        "meanwhile",
        ["new_member", "withdrawn", "own_setting", "regrouped"],
    )
    def test_each_kind_of_change_meanwhile_is_caught(self, world, make_role_user, meanwhile):
        l1 = group(world)
        ann = member(world, world["learner"], l1)
        ids = [world["mods"][0].pk]
        token = impact.change_group_modules(world["course"], l1, ids, None, None)["preview"][
            "impact_token"
        ]
        if meanwhile == "new_member":
            member(world, world["other"], l1)
        elif meanwhile == "withdrawn":
            Enrollment.objects.filter(pk=ann.pk).update(state="withdrawn")
        elif meanwhile == "own_setting":
            ModuleOverride.objects.create(enrollment=ann, module=world["mods"][0], available=True)
        else:
            Enrollment.objects.filter(pk=ann.pk).update(program=None)
        with pytest.raises(impact.Stale):
            impact.change_group_modules(world["course"], l1, ids, token, None)

    def test_an_unlinked_group_cant_be_given_new_settings(self, world):
        stray = Program.objects.create(name="Stray")
        with pytest.raises(Exception, match="doesn’t include this course"):
            impact.change_group_modules(world["course"], stray, [world["mods"][0].pk], None, None)

    def test_a_learner_group_change_is_previewed_and_keeps_own_settings(self, world):
        l1, l2 = group(world, "L1"), group(world, "L2")
        GroupModuleSetting.objects.create(program=l2, module=world["mods"][1], available=False)
        row = member(world, world["learner"], l1)
        ModuleOverride.objects.create(enrollment=row, module=world["mods"][0], available=False)
        rules.refresh([row])
        first = impact.change_group(row, l2, None)
        preview = first["preview"]
        assert preview["from"] == "L1" and preview["to"] == "L2"
        assert preview["losing"][0]["modules"] == ["Module B"]
        assert preview["own_settings"] == [
            {"title": "Module A", "own": "off", "matches_new_group": False}
        ]
        done = impact.change_group(row, l2, preview["impact_token"])
        assert done["saved"]
        assert off_for(row) == {world["mods"][0].pk, world["mods"][1].pk}
        assert ModuleOverride.objects.count() == 1


class TestTheConsole:
    def test_group_settings_preview_then_save_and_audit(self, client, world):
        from apps.audit.models import AuditLog

        l1 = group(world)
        member(world, world["learner"], l1)
        client.force_login(world["admin"])
        url = reverse("console_api:course-group-module-settings", args=[world["course"].pk, l1.pk])
        body = {"off_module_ids": [world["mods"][2].pk]}
        first = client.put(url, data=json.dumps(body), content_type="application/json")
        assert first.status_code == 200 and "preview" in first.json()
        token = first.json()["preview"]["impact_token"]
        stale = client.put(
            url, data=json.dumps({**body, "impact_token": "nope"}), content_type="application/json"
        )
        assert stale.status_code == 409 and "preview" in stale.json()
        saved = client.put(
            url, data=json.dumps({**body, "impact_token": token}), content_type="application/json"
        )
        assert saved.status_code == 200 and saved.json()["saved"] is True
        assert AuditLog.objects.filter(action="module.group_settings").exists()
        grid = client.get(reverse("console_api:course-group-modules", args=[world["course"].pk]))
        assert grid.json()["groups"][0]["off_module_ids"] == [world["mods"][2].pk]

    def test_own_settings_preview_then_save(self, client, world):
        row = member(world, world["learner"], group(world))
        client.force_login(world["admin"])
        url = reverse("console_api:enrollment-modules", args=[row.pk])
        body = {"overrides": {str(world["mods"][0].pk): "off"}}
        first = client.put(url, data=json.dumps(body), content_type="application/json")
        token = first.json()["preview"]["impact_token"]
        saved = client.put(
            url, data=json.dumps({**body, "impact_token": token}), content_type="application/json"
        )
        assert saved.status_code == 200
        listed = client.get(url).json()["modules"]
        assert listed[0]["own"] == "off" and listed[0]["state"] == "off"
        assert listed[0]["group_says"] == "on"

    def test_only_enrollment_managers(self, client, world):
        l1 = group(world)
        client.force_login(world["learner"])
        url = reverse("console_api:course-group-module-settings", args=[world["course"].pk, l1.pk])
        assert client.put(url, data="{}", content_type="application/json").status_code == 403


class TestAnOpenPracticeTicket:
    @pytest.fixture
    def ticket(self, client, make_role_user):
        from django.core.cache import cache

        cache.clear()  # the start endpoint is rate limited per user
        w = sim_course(make_role_user)
        approved_scenarios(3)
        program = Program.objects.create(name="L1")
        ProgramCourse.objects.create(program=program, course=w["course"], order=0)
        learner = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
        row = pin(learner, w["version"], program=program)
        client.force_login(learner)
        started = client.post(reverse("sim_api:start", args=[w["activity"].pk]))
        assert started.status_code in (200, 201)
        module = w["activity"].content_node.parent
        return {**w, "row": row, "learner": learner, "program": program, "module": module}

    def test_a_group_switching_it_off_holds_it_until_the_ticket_ends(self, ticket, client):
        ids = [ticket["module"].pk]
        first = impact.change_group_modules(ticket["course"], ticket["program"], ids, None, None)
        assert [r["email"] for r in first["preview"]["held"]] == ["lea@e.com"]
        assert first["preview"]["held"][0]["tickets"] == ["Practice ticket"]
        impact.change_group_modules(
            ticket["course"], ticket["program"], ids, first["preview"]["impact_token"], None
        )
        assert ticket["module"].pk not in off_for(ticket["row"])  # still theirs
        assert rules.is_node_held(ticket["learner"], ticket["activity"].content_node)
        # Read-only apart from the ticket: no new ticket, no completions.
        again = client.post(reverse("sim_api:start", args=[ticket["activity"].pk]))
        assert again.status_code in (200, 201)  # the open one is handed back
        reading = ticket["activity"].content_node.parent.children.first().activities.first()
        with pytest.raises(progress.NotFound):
            progress.complete_activity(ticket["learner"], reading.pk)
        # The ticket ends: the module goes.
        session = SimSession.objects.get(user=ticket["learner"])
        from apps.bot_sim import services as sims

        sims.abandon(session.pk, "skipped")
        rules.after_ticket(ticket["learner"].pk)  # what the commit hook runs
        assert ticket["module"].pk in off_for(ticket["row"])

    def test_no_new_ticket_in_a_held_module(self, ticket):
        from django.db import transaction

        from apps.bot_sim import services as sims
        from apps.bot_sim.errors import Conflict as SimConflict

        ids = [ticket["module"].pk]
        token = impact.change_group_modules(ticket["course"], ticket["program"], ids, None, None)[
            "preview"
        ]["impact_token"]
        impact.change_group_modules(ticket["course"], ticket["program"], ids, token, None)
        # What a start of another ticket in the module checks, under the enrollment's lock.
        with pytest.raises(SimConflict, match="finish the practice ticket"):
            with transaction.atomic():
                sims._check_module_under_lock(ticket["learner"], ticket["activity"])

    def test_a_start_after_the_group_switched_it_off_is_refused(self, ticket, client):
        SimSession.objects.filter(user=ticket["learner"]).update(state=SimSession.State.FINISHED)
        ids = [ticket["module"].pk]
        token = impact.change_group_modules(ticket["course"], ticket["program"], ids, None, None)[
            "preview"
        ]["impact_token"]
        impact.change_group_modules(ticket["course"], ticket["program"], ids, token, None)
        refused = client.post(reverse("sim_api:start", args=[ticket["activity"].pk]))
        assert refused.status_code == 404

    def test_a_ticket_started_after_the_preview_makes_the_confirm_stale(self, ticket):
        SimSession.objects.filter(user=ticket["learner"]).update(state=SimSession.State.FINISHED)
        ids = [ticket["module"].pk]
        token = impact.change_group_modules(ticket["course"], ticket["program"], ids, None, None)[
            "preview"
        ]["impact_token"]
        # The intern starts a ticket before the admin confirms.
        SimSession.objects.filter(user=ticket["learner"]).update(state=SimSession.State.OPEN)
        with pytest.raises(impact.Stale) as stale:
            impact.change_group_modules(ticket["course"], ticket["program"], ids, token, None)
        assert [r["email"] for r in stale.value.preview["held"]] == ["lea@e.com"]
        assert not GroupModuleSetting.objects.exists()

    def test_an_interns_own_always_off_is_refused_while_a_ticket_is_open(self, ticket):
        with pytest.raises(Conflict, match="practice ticket"):
            set_own(ticket["row"], {str(ticket["module"].pk): "off"})
        set_own(ticket["row"], {str(ticket["module"].pk): "on"})  # always on is fine
        assert ticket["module"].pk not in off_for(ticket["row"])

    def test_the_safety_net_settles_a_missed_follow_up(self, ticket):
        ids = [ticket["module"].pk]
        token = impact.change_group_modules(ticket["course"], ticket["program"], ids, None, None)[
            "preview"
        ]["impact_token"]
        impact.change_group_modules(ticket["course"], ticket["program"], ids, token, None)
        SimSession.objects.filter(user=ticket["learner"]).update(state=SimSession.State.ABANDONED)
        assert ticket["module"].pk not in off_for(ticket["row"])  # the hook didn't run
        assert rules.settle_drifted() == 1
        assert ticket["module"].pk in off_for(ticket["row"])


class TestModuleChoiceAtEnrolment:
    def test_only_differences_from_the_group_are_stored(self, world):
        l1 = group(world)
        GroupModuleSetting.objects.create(program=l1, module=world["mods"][2], available=False)
        row, _ = services.enroll(
            world["learner"],
            world["course"],
            program=l1,
            modules=[world["mods"][0].pk, world["mods"][1].pk],
        )
        assert not ModuleOverride.objects.exists()  # the choice matches the group's
        assert off_for(row) == {world["mods"][2].pk}

    def test_set_modules_still_works(self, world):
        row = member(world, world["learner"], group(world))
        modules.set_modules(row, [world["mods"][0].pk])
        assert off_for(row) == {world["mods"][1].pk, world["mods"][2].pk}
        assert ModuleOverride.objects.filter(available=False).count() == 2


class TestSafety:
    def test_a_group_named_by_settings_cant_be_deleted(self, world):
        l1 = group(world)
        GroupModuleSetting.objects.create(program=l1, module=world["mods"][0], available=False)
        with pytest.raises(ProtectedError):
            l1.delete()

    def test_the_migration_keeps_every_switched_off_module(self, world):
        import importlib

        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        row = pin(world["learner"], world["version"])
        ModuleExclusion.objects.create(enrollment=row, node=world["mods"][1])
        module = importlib.import_module("apps.enrollment.migrations.0005_module_access")
        state = MigrationExecutor(connection).loader.project_state(
            ("enrollment", "0005_module_access")
        )
        module.forward(state.apps, None)
        assert list(ModuleOverride.objects.values_list("module_id", "available")) == [
            (world["mods"][1].pk, False)
        ]
        assert rules.drifted([row]) == []  # the rules give exactly what they had
        assert access.disabled_module_ids(world["learner"], world["version"]) == {
            world["mods"][1].pk
        }
