"""An admin marks a lesson complete for some learners on one course (Enrollments → tick rows →
Mark lesson complete), for example when a video in it can't play in the tool.

* The lesson's required videos and readings are marked complete, with who marked them; the lesson
  is recorded complete and the next lesson opens.
* Quizzes are left alone: no attempt or score is made up. While one is unfinished the lesson is
  provisional (opens the next one, not counted as done).
* A lesson is chosen once and found in each person's own version (by `origin`).
* All or nothing: a withdrawn person, a lesson missing from someone's version or a module switched
  off for them saves nothing, audit included. People already complete are skipped.
* Needs `progress.mark_complete` (Admin by default); one audit row per person with a batch id.
"""

from __future__ import annotations

import pytest
from django.utils import timezone

from apps.accounts import rbac
from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.catalog import services as catalog
from apps.catalog.models import Activity, ContentNode
from apps.enrollment import rules
from apps.enrollment.models import Enrollment
from apps.progress import marking, reporting, services
from apps.progress.models import ActivityAttempt, ActivityProgress, LessonCompletion
from tests import test_enrollment_modules as _base
from tests.enrollment_helpers import course_with, pin
from tests.test_enrollment_console import call, u
from tests.test_module_rules import set_own

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

URL = "enrollment-bulk-mark-complete"


@pytest.fixture
def world(make_role_user):
    """Three modules in order (A, B, C), one lesson each; B's lesson has a section with a
    reading and a quiz. Lesson A also has a YouTube video. Three learners on it."""
    w = _base.world.__wrapped__(make_role_user)
    # Fresh copies: the ones built before the course was set to "in order" still say "free".
    w["lessons"] = [ContentNode.objects.get(pk=n.pk) for n in w["lessons"]]
    lesson_a = w["lessons"][0]
    Activity.objects.create(
        content_node=lesson_a,
        activity_type="video",
        title="Snowflake intro",
        config={"source": "youtube", "youtube_url": "https://youtu.be/dQw4w9WgXcQ"},
    )
    people = []
    for i in range(3):
        user = make_role_user(Role.Name.LEARNER, username=f"m{i}", email=f"m{i}@e.com")
        row = pin(user, w["version"])
        rules.refresh([row])
        people.append(row)
    w["rows"] = people
    return w


def ids(rows):
    return [r.pk for r in rows]


def post(client, user, rows, lesson, confirm=False):
    body = {"enrollment_ids": ids(rows), "lesson_id": lesson.pk}
    if confirm:
        body["confirm"] = True
    return call(client, user, "post", u(URL), body)


def state(user, activity):
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    return row.state if row else None


class TestLessons:
    def test_lists_each_module_with_its_lessons_by_first_copy(self, client, world):
        res = call(client, world["admin"], "get", u(URL) + f"?ids={world['rows'][0].pk}")
        assert res.status_code == 200, res.json()
        modules = res.json()["modules"]
        assert [m["title"] for m in modules] == ["Module A", "Module B", "Module C"]
        assert [m["lessons"][0]["id"] for m in modules] == [x.pk for x in world["lessons"]]

    def test_titles_follow_the_newest_version_but_ids_stay_the_first_copy(self, client, world):
        draft = catalog.get_or_create_draft(world["course"])
        copy = ContentNode.objects.get(course_version=draft, origin=world["lessons"][0])
        copy.title = "Lesson A (renamed)"
        copy.save(update_fields=["title"])
        draft.publish(world["admin"])
        res = call(client, world["admin"], "get", u(URL) + f"?ids={world['rows'][0].pk}")
        first = res.json()["modules"][0]["lessons"][0]
        assert first == {"id": world["lessons"][0].pk, "title": "Lesson A (renamed)"}

    def test_people_on_two_courses_are_refused(self, client, world, make_role_user):
        other = course_with(make_role_user, title="Other")
        row = pin(world["rows"][0].user, other["version"])
        res = call(client, world["admin"], "get", u(URL) + f"?ids={world['rows'][0].pk},{row.pk}")
        assert res.status_code == 400
        assert "only for one course" in res.json()["detail"]


class TestPreview:
    def test_says_what_would_be_marked_and_what_is_left_and_changes_nothing(self, client, world):
        res = post(client, world["admin"], world["rows"][:2], world["lessons"][1])
        assert res.status_code == 200, res.json()
        people = res.json()["lessons"][0]["people"]
        assert [p["status"] for p in people] == ["mark", "mark"]
        assert people[0]["to_mark"] == ["Read B", "Section read"]
        assert people[0]["left"] == ["Quiz B"]
        assert ActivityProgress.objects.count() == 0
        assert LessonCompletion.objects.count() == 0

    def test_already_complete_shows_as_done(self, client, world):
        post(client, world["admin"], world["rows"][:1], world["lessons"][0], confirm=True)
        res = post(client, world["admin"], world["rows"][:2], world["lessons"][0])
        assert [p["status"] for p in res.json()["lessons"][0]["people"]] == ["done", "mark"]

    def test_a_lesson_from_another_course_is_refused(self, client, world, make_role_user):
        other = course_with(make_role_user, title="Other")
        res = post(client, world["admin"], world["rows"][:1], other["first"])
        assert res.status_code == 404


class TestMark:
    def test_marks_videos_and_readings_and_opens_the_next_lesson(self, client, world):
        rows = world["rows"][:2]
        user = rows[0].user
        lesson_a, lesson_b = world["lessons"][0], world["lessons"][1]
        assert services.lock_of(user, lesson_b) is not None  # in order: B waits for A
        res = post(client, world["admin"], rows, lesson_a, confirm=True)
        assert res.status_code == 200, res.json()
        assert res.json() == {"saved": True, "marked": 2, "lessons": 1, "skipped": 0}
        for row in rows:
            for activity in Activity.objects.filter(content_node=lesson_a):
                progress = ActivityProgress.objects.get(user=row.user, activity=activity)
                assert progress.state == "completed" and progress.marked_by == world["admin"]
            done = LessonCompletion.objects.get(user=row.user, node=lesson_a)
            assert done.marked_by == world["admin"] and not done.provisional
            assert services.lock_of(row.user, lesson_b) is None
        # The third person wasn't ticked: nothing changes for them.
        assert not LessonCompletion.objects.filter(user=world["rows"][2].user).exists()

    def test_quizzes_are_left_alone_and_the_lesson_stays_provisional(self, client, world):
        row = world["rows"][0]
        for lesson in world["lessons"][:2]:
            post(client, world["admin"], [row], lesson, confirm=True)
        quiz = Activity.objects.get(title="Quiz B")
        assert state(row.user, quiz) is None
        assert not ActivityAttempt.objects.filter(user=row.user).exists()
        assert state(row.user, Activity.objects.get(title="Section read")) == "completed"
        done = LessonCompletion.objects.get(user=row.user, node=world["lessons"][1])
        assert done.provisional  # opens the next lesson, not counted as done
        assert services.lock_of(row.user, world["lessons"][2]) is None

    def test_work_the_learner_already_did_keeps_its_own_record(self, client, world):
        row = world["rows"][0]
        read = Activity.objects.get(title="Read A")
        earlier = timezone.now() - timezone.timedelta(days=1)
        ActivityProgress.objects.create(
            user=row.user,
            activity=read,
            state="completed",
            started_at=earlier,
            completed_at=earlier,
        )
        post(client, world["admin"], [row], world["lessons"][0], confirm=True)
        own = ActivityProgress.objects.get(user=row.user, activity=read)
        assert own.marked_by is None and own.completed_at == earlier

    def test_finds_the_lesson_in_each_persons_version(self, client, world, make_role_user):
        draft = catalog.get_or_create_draft(world["course"])
        draft.publish(world["admin"])
        user = make_role_user(Role.Name.LEARNER, username="newer", email="newer@e.com")
        newer = pin(user, draft)
        rules.refresh([newer])
        rows = [world["rows"][0], newer]
        res = post(client, world["admin"], rows, world["lessons"][0], confirm=True)
        assert res.json()["marked"] == 2
        their_copy = ContentNode.objects.get(course_version=draft, origin=world["lessons"][0])
        assert LessonCompletion.objects.filter(user=user, node=their_copy).exists()
        assert not LessonCompletion.objects.filter(user=user, node=world["lessons"][0]).exists()

    def test_people_already_complete_are_skipped_without_an_audit_row(self, client, world):
        rows = world["rows"][:2]
        post(client, world["admin"], rows[:1], world["lessons"][0], confirm=True)
        res = post(client, world["admin"], rows, world["lessons"][0], confirm=True)
        assert res.json() == {"saved": True, "marked": 1, "lessons": 1, "skipped": 1}
        assert AuditLog.objects.filter(action="progress.mark_complete").count() == 2

    def test_one_audit_row_per_person_with_a_shared_batch(self, client, world):
        rows = world["rows"]
        post(client, world["admin"], rows, world["lessons"][1], confirm=True)
        entries = list(AuditLog.objects.filter(action="progress.mark_complete"))
        assert sorted(int(e.target_id) for e in entries) == sorted(ids(rows))
        assert len({e.changes["batch"] for e in entries}) == 1
        assert entries[0].changes["lesson"] == "Lesson B"
        assert entries[0].changes["marked"] == ["Read B", "Section read"]
        assert entries[0].changes["left_for_them"] == ["Quiz B"]


class TestAllOrNothing:
    def nothing_saved(self):
        assert ActivityProgress.objects.count() == 0
        assert LessonCompletion.objects.count() == 0
        assert not AuditLog.objects.filter(action="progress.mark_complete").exists()

    def test_a_withdrawn_person_saves_nothing(self, client, world):
        rows = world["rows"]
        Enrollment.objects.filter(pk=rows[2].pk).update(state=Enrollment.State.WITHDRAWN)
        res = post(client, world["admin"], rows, world["lessons"][0], confirm=True)
        assert res.status_code == 409
        assert "m2@e.com" in res.json()["detail"] or "withdrawn" in res.json()["detail"]
        self.nothing_saved()

    def test_a_lesson_missing_from_someones_version_saves_nothing(
        self, client, world, make_role_user
    ):
        draft = catalog.get_or_create_draft(world["course"])
        module = ContentNode.objects.get(course_version=draft, origin=world["mods"][2])
        added = catalog.add_node(module, title="Lesson C2")
        draft.publish(world["admin"])
        user = make_role_user(Role.Name.LEARNER, username="newer", email="newer@e.com")
        pin(user, draft)
        res = post(client, world["admin"], world["rows"], added, confirm=True)
        # The lesson only exists in the new version: everyone on the old one is missing it.
        assert res.status_code == 409
        assert "version without this lesson" in res.json()["detail"]
        self.nothing_saved()

    def test_a_module_switched_off_for_someone_saves_nothing(self, client, world):
        rows = world["rows"]
        set_own(rows[1], {str(world["mods"][0].pk): "off"})
        preview = post(client, world["admin"], rows, world["lessons"][0])
        assert [p["status"] for p in preview.json()["lessons"][0]["people"]] == [
            "mark",
            "off",
            "mark",
        ]
        res = post(client, world["admin"], rows, world["lessons"][0], confirm=True)
        assert res.status_code == 409 and "switched off" in res.json()["detail"]
        self.nothing_saved()


class TestPermission:
    def test_needs_mark_complete(self, client, world, make_role_user):
        trainer = make_role_user(Role.Name.TRAINER, username="tr", email="tr@e.com")
        res = post(client, trainer, world["rows"][:1], world["lessons"][0], confirm=True)
        assert res.status_code == 403
        assert not LessonCompletion.objects.exists()

    def test_admin_role_has_it(self, world):
        assert rbac.can(world["admin"], "progress.mark_complete")


class TestAfterwards:
    def test_learner_report_says_who_marked_it(self, client, world):
        row = world["rows"][0]
        post(client, world["admin"], [row], world["lessons"][0], confirm=True)
        detail = reporting.learner_detail(row.user)
        entries = {a["title"]: a for a in detail["courses"][0]["activities"]}
        assert entries["Snowflake intro"]["marked_by"]["name"]
        assert entries["Read B"]["marked_by"] is None

    def test_reopening_it_clears_who_marked_it(self, client, world):
        row = world["rows"][0]
        post(client, world["admin"], [row], world["lessons"][0], confirm=True)
        read = Activity.objects.get(title="Read A")
        services.uncomplete_activity(row.user, read.pk)
        progress = ActivityProgress.objects.get(user=row.user, activity=read)
        assert progress.state == "started" and progress.marked_by is None
        services.complete_activity(row.user, read.pk)
        assert ActivityProgress.objects.get(pk=progress.pk).marked_by is None


def test_only_videos_and_readings_are_markable():
    assert marking.MARKABLE == ("video", "reading")


def post_many(client, user, rows, lessons, confirm=False):
    body = {"enrollment_ids": ids(rows), "lesson_ids": [n.pk for n in lessons]}
    if confirm:
        body["confirm"] = True
    return call(client, user, "post", u(URL), body)


class TestSeveralLessons:
    def test_preview_is_per_lesson_in_course_order_whatever_order_they_were_ticked(
        self, client, world
    ):
        a, b, c = world["lessons"]
        res = post_many(client, world["admin"], world["rows"][:1], [c, a, b, a])
        assert res.status_code == 200, res.json()
        assert [x["lesson"]["id"] for x in res.json()["lessons"]] == [a.pk, b.pk, c.pk]
        assert not LessonCompletion.objects.exists()

    def test_marks_every_lesson_for_everyone_with_one_batch(self, client, world):
        rows = world["rows"][:2]
        a, b, c = world["lessons"]
        res = post_many(client, world["admin"], rows, [b, a], confirm=True)
        assert res.status_code == 200, res.json()
        assert res.json() == {"saved": True, "marked": 2, "lessons": 2, "skipped": 0}
        for row in rows:
            assert LessonCompletion.objects.filter(user=row.user, node__in=[a, b]).count() == 2
            assert services.lock_of(row.user, c) is None  # B is provisional: C opens
        entries = list(AuditLog.objects.filter(action="progress.mark_complete"))
        assert len(entries) == 4 and len({e.changes["batch"] for e in entries}) == 1
        assert {e.changes["lesson"] for e in entries} == {"Lesson A", "Lesson B"}

    def test_a_problem_on_any_lesson_saves_nothing_and_names_the_lesson(self, client, world):
        rows = world["rows"]
        set_own(rows[1], {str(world["mods"][1].pk): "off"})
        a, b, _ = world["lessons"]
        res = post_many(client, world["admin"], rows, [a, b], confirm=True)
        assert res.status_code == 409
        assert "switched off" in res.json()["detail"] and "Lesson B" in res.json()["detail"]
        assert not LessonCompletion.objects.exists()
        assert not ActivityProgress.objects.exists()
        assert not AuditLog.objects.filter(action="progress.mark_complete").exists()

    def test_none_or_too_many_lessons_are_refused(self, client, world):
        assert post_many(client, world["admin"], world["rows"][:1], []).status_code == 400
        too_many = {"enrollment_ids": ids(world["rows"][:1]), "lesson_ids": [1] * 31}
        assert call(client, world["admin"], "post", u(URL), too_many).status_code == 400
