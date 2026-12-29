"""Lessons switched on and off, like modules: several sets of a quiz can sit in one module, one
lesson each, with each intern given theirs.

The rule and the previews are the modules' own (`enrollment.rules`, `enrollment.impact`); these
tests are about what is different for a lesson: it is hidden and refused everywhere on its own,
it combines with its module's setting, and it follows the learner to a new version."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.bot_sim.models import SimSession
from apps.catalog import services as catalog
from apps.catalog.models import Activity, ContentNode
from apps.catalog.views import _tree_for
from apps.enrollment import access, impact, migration, modules, rules, services
from apps.enrollment.errors import Conflict, EnrollmentError
from apps.enrollment.models import (
    Enrollment,
    GroupModuleSetting,
    ModuleExclusion,
    ModuleOverride,
    Program,
    ProgramCourse,
)
from apps.progress import dashboard, marking, reporting, summary
from apps.progress import services as progress
from apps.progress.models import ActivityProgress, LessonCompletion
from tests.enrollment_helpers import QUESTIONS, pin
from tests.sim_helpers import approved_scenarios, make_session, sim_course

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


def quiz_in(node, title):
    return Activity.objects.create(
        content_node=node,
        activity_type="mcq",
        title=title,
        config={"questions": QUESTIONS, "pass_threshold": 1},
        max_attempts=3,
    )


@pytest.fixture
def world(make_role_user):
    """v1: Basics (one lesson), Assessment (Set A, Set B, Set C, a quiz each), Wrap up."""
    admin = make_role_user(Role.Name.ADMIN, username="adm", email="adm@e.com")
    lea = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    sam = make_role_user(Role.Name.LEARNER, username="sam", email="sam@e.com")
    course = catalog.create_course(title="Course", user=admin)
    v1 = catalog.open_version(course)
    out = {"course": course, "v1": v1, "admin": admin, "lea": lea, "sam": sam}
    basics = catalog.add_node(v1.root_node, title="Basics")
    out["intro"] = catalog.add_node(basics, title="Intro")
    Activity.objects.create(
        content_node=out["intro"],
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    out["tests"] = catalog.add_node(v1.root_node, title="Assessment")
    for name in "ABC":
        out[name] = catalog.add_node(out["tests"], title=f"Set {name}")
        out[f"quiz{name}"] = quiz_in(out[name], f"Quiz {name}")
    wrap = catalog.add_node(v1.root_node, title="Wrap up")
    out["end"] = catalog.add_node(wrap, title="End")
    out["basics"], out["wrap"] = basics, wrap
    catalog.set_learning_order(v1, "sequential")
    v1.publish(admin)
    return out


def own(row, lessons, mods=None, by=None):
    """Preview, then save, one person's own settings."""
    args = (mods or {}, None, by, lessons)
    token = impact.change_own(row, *args)["preview"]["impact_token"]
    return impact.change_own(row, args[0], token, by, lessons)


def set_group(world, program, off_mods, off_lessons):
    course, by = world["course"], world["admin"]
    first = impact.change_group_modules(course, program, off_mods, None, by, off_lessons)
    token = first["preview"]["impact_token"]
    return impact.change_group_modules(course, program, off_mods, token, by, off_lessons)


def group(world, name="L1"):
    program = Program.objects.create(name=name)
    ProgramCourse.objects.create(program=program, course=world["course"], order=0)
    return program


def titles_seen(user, version):
    root = _tree_for(user, version)["root"]
    return {m["title"]: [n["title"] for n in m["children"]] for m in root["children"]}


def only_set_a(world, user="lea"):
    row = pin(world[user], world["v1"])
    own(row, {world["B"].pk: "off", world["C"].pk: "off"})
    return row


class TestWhatTheLearnerGets:
    def test_only_their_set_is_in_the_course(self, world):
        only_set_a(world)
        assert titles_seen(world["lea"], world["v1"]) == {
            "Basics": ["Intro"],
            "Assessment": ["Set A"],
            "Wrap up": ["End"],
        }

    def test_someone_else_is_not_affected(self, world):
        only_set_a(world)
        pin(world["sam"], world["v1"])
        assert titles_seen(world["sam"], world["v1"])["Assessment"] == ["Set A", "Set B", "Set C"]

    def test_the_other_sets_are_refused_even_by_direct_request(self, world):
        only_set_a(world)
        with pytest.raises(progress.NotFound):
            progress.start_activity(world["lea"], world["quizB"].pk)
        with pytest.raises(progress.NotFound):
            progress.submit_attempt(world["lea"], world["quizB"].pk, [[0]])
        with pytest.raises(progress.NotFound):
            progress.complete_lesson(world["lea"], world["B"].pk)
        assert not ActivityProgress.objects.filter(activity=world["quizB"]).exists()

    def test_a_section_of_a_lesson_that_is_off_is_refused_too(self, world):
        row = pin(world["lea"], world["v1"])
        section = ContentNode.objects.create(
            course_version=world["v1"], parent=world["B"], kind="subtopic", title="Part", slug="p"
        )
        inside = quiz_in(section, "Inner")
        own(row, {world["B"].pk: "off"})
        assert access.is_node_disabled(world["lea"], section)
        with pytest.raises(progress.NotFound):
            progress.start_activity(world["lea"], inside.pk)

    def test_the_order_does_not_wait_for_a_set_they_do_not_have(self, world):
        only_set_a(world)
        for lesson in (world["intro"], world["A"]):
            LessonCompletion.objects.create(
                user=world["lea"], node=lesson, completed_at=timezone.now()
            )
        assert progress.lock_of(world["lea"], world["end"]) is None

    def test_counts_leave_the_other_sets_out_in_every_view(self, world):
        row = only_set_a(world)
        course = summary.course_summary(world["lea"], row)
        assert course["lessons_total"] == 3
        assert [q["title"] for q in course["quizzes"]] == ["Quiz A"]
        tests = next(m for m in course["modules"] if m["title"] == "Assessment")
        assert [n["title"] for n in tests["lessons"]] == ["Set A"]
        progress.start_activity(world["lea"], world["intro"].activities.get().pk)
        detail = reporting.learner_detail(world["lea"])
        assert detail["courses"][0]["lessons_total"] == 3

    def test_the_dashboard_batch_agrees_with_the_single_view(self, world):
        rows = [only_set_a(world), pin(world["sam"], world["v1"])]
        own(rows[1], {world[x].pk: "off" for x in "ABC"})
        found = list(dashboard.enrollments())
        single = [summary.course_summary(r.user, r) for r in found]
        report = {}
        together = dashboard.summaries(found, report=report)
        assert [c["modules"] for c in together] == [c["modules"] for c in single]
        assert sorted(c["lessons_total"] for c in together) == [2, 3]
        assert report["unexpected"] == 0

    def test_work_already_done_is_kept_and_comes_back(self, world):
        row = pin(world["lea"], world["v1"])
        progress.start_activity(world["lea"], world["intro"].activities.get().pk)
        progress.complete_activity(world["lea"], world["intro"].activities.get().pk)
        progress.complete_lesson(world["lea"], world["intro"].pk)
        progress.submit_attempt(world["lea"], world["quizA"].pk, [[0]])
        own(row, {world["A"].pk: "off"})
        seen = progress.course_progress(world["lea"], world["v1"].pk)
        assert world["quizA"].pk not in seen["attempts"]
        detail = reporting.learner_detail(world["lea"])["courses"][0]
        assert [a["title"] for a in detail["switched_off"]] == ["Quiz A"]
        own(row, {})
        seen = progress.course_progress(world["lea"], world["v1"].pk)
        assert seen["attempts"][world["quizA"].pk]["count"] == 1


class TestTogetherWithTheModule:
    def test_a_module_with_every_set_off_disappears(self, world):
        row = pin(world["lea"], world["v1"])
        own(row, {world[x].pk: "off" for x in "ABC"})
        assert "Assessment" not in titles_seen(world["lea"], world["v1"])
        assert world["tests"].pk in access.disabled_node_ids(world["lea"], world["v1"])
        # It is still "on" for the admin: giving them a set is all it takes.
        assert rules.states([row])[row.pk][world["tests"].pk] == "on"
        own(row, {world["B"].pk: "off", world["C"].pk: "off"})
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set A"]

    def test_the_module_off_hides_a_lesson_that_is_on(self, world):
        row = pin(world["lea"], world["v1"])
        own(row, {world["A"].pk: "on"}, {world["tests"].pk: "off"})
        assert "Assessment" not in titles_seen(world["lea"], world["v1"])
        with pytest.raises(progress.NotFound):
            progress.start_activity(world["lea"], world["quizA"].pk)

    def test_switching_the_module_off_and_on_brings_the_same_set_back(self, world):
        row = only_set_a(world)
        off = {world["B"].pk: "off", world["C"].pk: "off"}
        own(row, off, {world["tests"].pk: "off"})
        own(row, off, {})
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set A"]

    def test_hidden_until_it_opens_and_the_rest_off_leaves_no_empty_module(self, world):
        from apps.progress.models import QuizVisibility

        only_set_a(world)
        config = {**world["quizA"].config, "exam_mode": True}
        config["opens_at"] = (timezone.now() + timedelta(days=9)).isoformat()
        Activity.objects.filter(pk=world["quizA"].pk).update(config=config)
        QuizVisibility.objects.create(quiz=world["quizA"], mode=QuizVisibility.Mode.UNTIL_OPEN)
        assert "Assessment" not in titles_seen(world["lea"], world["v1"])


class TestGroups:
    def test_a_group_has_every_set_off_and_each_intern_gets_their_own(self, world):
        program = group(world)
        rows = {n: pin(world[n], world["v1"], program=program) for n in ("lea", "sam")}
        set_group(world, program, [], [world[x].pk for x in "ABC"])
        assert "Assessment" not in titles_seen(world["lea"], world["v1"])
        own(rows["lea"], {world["A"].pk: "on"})
        own(rows["sam"], {world["C"].pk: "on"})
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set A"]
        assert titles_seen(world["sam"], world["v1"])["Assessment"] == ["Set C"]

    def test_saving_only_modules_leaves_the_lessons_as_they_are(self, world):
        """A browser tab from before this existed doesn't send lessons."""
        program = group(world)
        row = pin(world["lea"], world["v1"], program=program)
        set_group(world, program, [], [world["B"].pk])
        set_group(world, program, [world["wrap"].pk], None)
        off = set(modules.excluded_of(row))
        assert off == {world["B"].pk, world["wrap"].pk}
        own(row, {world["C"].pk: "off"})
        own(row, None, {world["basics"].pk: "off"})
        assert world["C"].pk in modules.excluded_of(row)

    def test_the_preview_names_the_lesson_with_its_module_and_the_work(self, world):
        program = group(world)
        pin(world["lea"], world["v1"], program=program)
        progress.complete_activity(world["lea"], world["intro"].activities.get().pk)
        progress.complete_lesson(world["lea"], world["intro"].pk)
        progress.submit_attempt(world["lea"], world["quizA"].pk, [[0]])
        preview = impact.change_group_modules(
            world["course"], program, [], None, world["admin"], [world["A"].pk]
        )["preview"]
        (person,) = preview["losing"]
        assert person["modules"] == ["Assessment › Set A"]
        assert person["work"]["quiz_attempts"] == 1
        assert person["work"]["lessons_total"] == 1

    def test_a_module_and_its_lesson_going_together_are_said_once(self, world):
        program = group(world)
        pin(world["lea"], world["v1"], program=program)
        progress.complete_activity(world["lea"], world["intro"].activities.get().pk)
        progress.complete_lesson(world["lea"], world["intro"].pk)
        progress.submit_attempt(world["lea"], world["quizA"].pk, [[0]])
        preview = impact.change_group_modules(
            world["course"], program, [world["tests"].pk], None, world["admin"], [world["A"].pk]
        )["preview"]
        (person,) = preview["losing"]
        assert person["modules"] == ["Assessment"]
        assert person["work"]["quiz_attempts"] == 1
        assert person["work"]["lessons_total"] == 3

    def test_a_lesson_changed_inside_a_module_that_is_off_changes_nothing_for_them(self, world):
        program = group(world)
        pin(world["lea"], world["v1"], program=program)
        set_group(world, program, [world["tests"].pk], [])
        preview = impact.change_group_modules(
            world["course"], program, [world["tests"].pk], None, world["admin"], [world["A"].pk]
        )["preview"]
        assert preview["losing"] == []


class TestRefusals:
    def test_a_lesson_is_not_accepted_as_a_module_or_the_other_way_round(self, world):
        row = pin(world["lea"], world["v1"])
        with pytest.raises(EnrollmentError):
            impact.change_own(row, {world["A"].pk: "off"}, None, None)
        with pytest.raises(EnrollmentError):
            impact.change_own(row, {}, None, None, {world["tests"].pk: "off"})

    def test_a_lesson_of_another_course_is_refused(self, world):
        other = catalog.create_course(title="Other", user=world["admin"])
        v = catalog.open_version(other)
        stray = catalog.add_node(catalog.add_node(v.root_node, title="M"), title="L")
        row = pin(world["lea"], world["v1"])
        with pytest.raises(EnrollmentError):
            impact.change_own(row, {}, None, None, {stray.pk: "off"})
        with pytest.raises(EnrollmentError):
            services.enroll(world["sam"], world["course"], lessons_off=[stray.pk])

    def test_a_stale_token_saves_nothing(self, world):
        row = pin(world["lea"], world["v1"])
        token = impact.change_own(row, {}, None, None, {world["A"].pk: "off"})["preview"][
            "impact_token"
        ]
        own(row, {world["B"].pk: "off"})
        with pytest.raises(impact.Stale):
            impact.change_own(row, {}, token, None, {world["A"].pk: "off"})
        assert modules.excluded_of(row) == {world["B"].pk}


class TestMarkingComplete:
    def test_a_lesson_that_is_off_for_someone_cannot_be_marked(self, world):
        row = pin(world["lea"], world["v1"])
        own(row, {world["intro"].pk: "off"})
        row = Enrollment.objects.select_related("user", "version").get(pk=row.pk)
        found = marking.preview([row], world["course"], [world["intro"].pk])
        assert found["lessons"][0]["people"][0]["status"] == "off"


class TestExamPage:
    def test_only_those_who_have_the_set_are_listed(self, world):
        config = {**world["quizB"].config, "time_limit_minutes": 30}
        Activity.objects.filter(pk=world["quizB"].pk).update(config=config)
        only_set_a(world)
        pin(world["sam"], world["v1"])
        detail = reporting.quiz_detail(world["quizB"])
        assert [u["email"] for u in detail["learners"]] == ["sam@e.com"]


class TestEnrolling:
    def test_choosing_the_set_when_enrolling(self, world):
        row, _ = services.enroll(
            world["lea"], world["course"], lessons_off=[world["A"].pk, world["C"].pk]
        )
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set B"]
        assert ModuleOverride.objects.filter(enrollment=row).count() == 2

    def test_choosing_only_modules_still_follows_the_group_for_lessons(self, world):
        program = group(world)
        GroupModuleSetting.objects.create(program=program, module=world["A"], available=False)
        row, _ = services.enroll(
            world["lea"],
            world["course"],
            program=program,
            modules=[world["tests"].pk, world["wrap"].pk],
        )
        assert modules.excluded_of(row) == {world["A"].pk, world["basics"].pk}
        assert not ModuleOverride.objects.filter(module=world["A"]).exists()


def next_version(world, *, new_set=None, new_module=None):
    draft = catalog.get_or_create_draft(world["course"])
    tests = ContentNode.objects.get(course_version=draft, title="Assessment")
    if new_set:
        quiz_in(catalog.add_node(tests, title=new_set), new_set)
    if new_module:
        mod = catalog.add_node(draft.root_node, title=new_module)
        catalog.add_node(mod, title=f"{new_module} lesson")
    draft.publish(world["admin"])
    return draft


class TestMovingVersions:
    def test_their_set_is_still_their_set(self, world):
        row = only_set_a(world)
        v2 = next_version(world)
        migration.apply(row, to_version_id=v2.pk)
        assert titles_seen(world["lea"], v2)["Assessment"] == ["Set A"]
        kept = ModuleExclusion.objects.filter(enrollment=row).values_list(
            "node__course_version_id", flat=True
        )
        assert set(kept) == {v2.pk}

    def test_a_new_set_is_listed_and_can_be_switched_off_in_the_move(self, world):
        row = only_set_a(world)
        v2 = next_version(world, new_set="Set D")
        d = ContentNode.objects.get(course_version=v2, title="Set D")
        shown = migration.preview(row)
        tests = next(m for m in shown["modules"] if m["title"] == "Assessment")
        assert {n["title"]: n["status"] for n in tests["lessons"]} == {
            "Set B": "off",
            "Set C": "off",
            "Set D": "new",
        }
        assert shown["counts"]["modules_new"] == 0
        migration.apply(row, to_version_id=v2.pk, new_off={d.pk})
        assert titles_seen(world["lea"], v2)["Assessment"] == ["Set A"]

    @pytest.mark.parametrize("what", ["lesson", "module"])
    def test_something_new_their_group_has_off_stays_off(self, world, what):
        program = group(world)
        row = pin(world["lea"], world["v1"], program=program)
        v2 = next_version(world, new_set="Set D", new_module="Extra")
        name = "Set D" if what == "lesson" else "Extra"
        new = ContentNode.objects.get(course_version=v2, title=name)
        GroupModuleSetting.objects.create(program=program, module=new, available=False)
        migration.apply(row, to_version_id=v2.pk)
        assert modules.excluded_of(row) == {new.pk}
        # It follows the group, rather than being an own setting: the group can switch it on.
        assert not ModuleOverride.objects.filter(enrollment=row).exists()

    def test_only_something_new_can_be_switched_off_in_a_move(self, world):
        row = only_set_a(world)
        v2 = next_version(world)
        a = ContentNode.objects.get(course_version=v2, title="Set A")
        with pytest.raises(EnrollmentError):
            migration.apply(row, to_version_id=v2.pk, new_off={a.pk})

    def test_work_in_a_set_that_is_off_is_not_shown_but_moves(self, world):
        row = pin(world["lea"], world["v1"])
        progress.complete_activity(world["lea"], world["intro"].activities.get().pk)
        progress.complete_lesson(world["lea"], world["intro"].pk)
        progress.submit_attempt(world["lea"], world["quizA"].pk, [[0]])
        own(row, {world["A"].pk: "off"})
        v2 = next_version(world)
        shown = migration.preview(row)
        assert "Set A" not in [n["title"] for n in shown["lessons"]]
        migration.apply(row, to_version_id=v2.pk)
        moved = ActivityProgress.objects.get(user=world["lea"], activity__title="Quiz A")
        assert moved.activity.content_node.course_version_id == v2.pk


class TestPracticeTickets:
    @pytest.fixture
    def ticket(self, make_role_user):
        """A learner with a ticket open in the first of two lessons of a module."""
        w = sim_course(make_role_user)
        w["learner"] = make_role_user(Role.Name.LEARNER, username="tic", email="tic@e.com")
        (scenario,) = approved_scenarios(1)
        version = w["activity"].content_node.course_version
        lesson = w["activity"].content_node
        extra = ContentNode.objects.create(
            course_version=version, parent=lesson.parent, kind="topic", title="Other", slug="o"
        )
        program = Program.objects.create(name="L1")
        ProgramCourse.objects.create(program=program, course=version.course, order=0)
        row = pin(w["learner"], version, program=program)
        make_session(w["learner"], w["activity"], scenario)
        return {**w, "row": row, "lesson": lesson, "extra": extra, "program": program}

    def test_the_group_switching_the_lesson_off_waits_for_the_ticket(self, ticket):
        world = {"course": ticket["lesson"].course_version.course, "admin": ticket["admin"]}
        result = set_group(world, ticket["program"], [], [ticket["lesson"].pk, ticket["extra"].pk])
        (kept,) = result["preview"]["held"]
        assert kept["modules"][0].endswith(ticket["lesson"].title)
        assert rules.is_node_held(ticket["learner"], ticket["lesson"])
        assert modules.excluded_of(ticket["row"]) == {ticket["extra"].pk}
        SimSession.objects.update(state=SimSession.State.FINISHED)
        rules.after_ticket(ticket["learner"].pk)
        assert ticket["lesson"].pk in modules.excluded_of(ticket["row"])

    def test_their_own_always_off_is_refused_while_it_is_open(self, ticket):
        with pytest.raises(Conflict):
            impact.change_own(ticket["row"], {}, None, None, {ticket["lesson"].pk: "off"})
        impact.change_own(ticket["row"], {}, None, None, {ticket["extra"].pk: "off"})


class TestThroughTheConsole:
    @pytest.fixture
    def api(self, client, world):
        client.force_login(world["admin"])

        def call(method, url, body=None):
            return getattr(client, method)(
                url, *([json.dumps(body)] if body is not None else []), "application/json"
            )

        return call

    def test_one_person(self, world, client, api):
        row = pin(world["lea"], world["v1"])
        url = reverse("console_api:enrollment-modules", args=[row.pk])
        shown = client.get(url).json()["modules"]
        assert [n["title"] for n in shown[1]["lessons"]] == ["Set A", "Set B", "Set C"]
        body = {"overrides": {}, "lesson_overrides": {str(world["B"].pk): "off"}}
        preview = api("put", url, body).json()["preview"]
        assert preview["modules"][0]["title"] == "Assessment › Set B"
        body["impact_token"] = preview["impact_token"]
        saved = api("put", url, body).json()
        assert saved["saved"] is True
        # The row's count is of modules: a lesson that is off isn't one of them.
        assert saved["modules"] == {"enabled": 3, "total": 3}
        assert saved["lessons"] == {"enabled": 4, "total": 5}
        entry = AuditLog.objects.filter(action="module.override").latest("pk")
        assert entry.changes["after"] == {"Assessment › Set B": "off"}

    def test_several_people(self, world, client, api):
        rows = [pin(world["lea"], world["v1"]), only_set_a(world, "sam")]
        url = reverse("console_api:enrollment-bulk-modules")
        ids = [r.pk for r in rows]
        shown = client.get(url, {"ids": ",".join(map(str, ids))}).json()["modules"]
        status = {n["title"]: n["status"] for n in shown[1]["lessons"]}
        assert status == {"Set A": "enabled", "Set B": "mixed", "Set C": "mixed"}
        changes = {str(world["B"].pk): "on", str(world["A"].pk): "off"}
        body = {"enrollment_ids": ids, "changes": changes}
        preview = api("post", url, body).json()["preview"]
        by_title = {m["title"]: m for m in preview["modules"]}
        assert by_title["Assessment › Set B"]["gaining"] == 1
        assert by_title["Assessment › Set A"]["losing"] == 2
        api("post", url, {**body, "impact_token": preview["impact_token"]})
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set B", "Set C"]
        assert titles_seen(world["sam"], world["v1"])["Assessment"] == ["Set B"]

    def test_several_people_a_lesson_on_in_a_module_that_is_off(self, world, api):
        row = pin(world["lea"], world["v1"])
        own(row, {world["A"].pk: "off"}, {world["tests"].pk: "off"})
        url = reverse("console_api:enrollment-bulk-modules")
        body = {"enrollment_ids": [row.pk], "changes": {str(world["A"].pk): "on"}}
        (entry,) = api("post", url, body).json()["preview"]["modules"]
        assert (entry["gaining"], entry["already"], entry["module_off"]) == (0, 0, 1)

    def test_a_group(self, world, client, api):
        program = group(world)
        url = reverse(
            "console_api:course-group-module-settings", args=[world["course"].pk, program.pk]
        )
        body = {"off_module_ids": [], "off_lesson_ids": [world["C"].pk]}
        token = api("put", url, body).json()["preview"]["impact_token"]
        assert api("put", url, {**body, "impact_token": token}).json()["saved"] is True
        (shown,) = client.get(url).json()["groups"]
        assert (shown["off_module_ids"], shown["off_lesson_ids"]) == ([], [world["C"].pk])

    def test_enrolling_with_a_set(self, world, client, api):
        options = client.get(reverse("console_api:enrollment-options")).json()
        lessons = options["courses"][0]["modules"][1]["lessons"]
        assert [n["title"] for n in lessons] == ["Set A", "Set B", "Set C"]
        body = {
            "user_ids": [world["lea"].pk],
            "course_id": world["course"].pk,
            "off_lesson_ids": [world["B"].pk, world["C"].pk],
        }
        answer = api("post", reverse("console_api:enrollments"), body)
        assert answer.status_code == 200, answer.content
        assert titles_seen(world["lea"], world["v1"])["Assessment"] == ["Set A"]

    @pytest.mark.parametrize("bad", ["x", [True], ["1"]])
    def test_a_bad_lesson_list_is_a_400(self, world, api, bad):
        body = {
            "user_ids": [world["lea"].pk],
            "course_id": world["course"].pk,
            "off_lesson_ids": bad,
        }
        assert api("post", reverse("console_api:enrollments"), body).status_code == 400
        assert not Enrollment.objects.filter(user=world["lea"]).exists()
