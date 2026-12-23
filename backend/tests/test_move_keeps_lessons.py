"""What a move to a newer version may not take away: a lesson's tick when the move adds nothing to
do, and finished videos and readings when only a setting that doesn't matter changed. And what the
bulk move says about what does stay behind."""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog import services as catalog
from apps.catalog.models import Activity, ContentNode
from apps.enrollment import migration, services
from apps.progress import marking
from apps.progress import services as progress
from apps.progress.models import ActivityAttempt, ActivityProgress, LessonCompletion
from tests.enrollment_helpers import course_with
from tests.test_quiz_schedule import client_for

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

RIGHT, WRONG = [[0]], [[1]]


@pytest.fixture
def world(make_role_user):
    """A course in order: "First" has a reading and a quiz, "Second" a reading and a video."""
    w = course_with(make_role_user, publish=False, order="sequential")
    w["video"] = Activity.objects.create(
        content_node=w["second"],
        activity_type="video",
        title="Video",
        config={
            "source": "youtube",
            "youtube_url": "https://youtu.be/dQw4w9WgXcQ",
            "completion_threshold": 0.9,
            "max_credited_rate": 1,
        },
    )
    w["version"].publish(w["admin"])
    w["lea"] = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    w["enrollment"], _ = services.enroll(w["lea"], w["course"])
    return w


def publish(world, edit=None):
    draft = catalog.get_or_create_draft(world["course"])
    if edit:
        edit(draft)
    draft.publish(world["admin"])
    return draft


def activity(version, title):
    return Activity.objects.get(content_node__course_version=version, title=title)


def configure(title, **values):
    def edit(draft):
        a = activity(draft, title)
        a.config = {**a.config, **values}
        a.save()

    return edit


def move(world, version):
    return migration.apply(world["enrollment"], to_version_id=version.pk, by=world["admin"])


def lesson(version, title="First"):
    return ContentNode.objects.get(course_version=version, title=title)


def tick(world, version, title="First"):
    return LessonCompletion.objects.filter(user=world["lea"], node=lesson(version, title)).first()


def second_is_open(world, version):
    return progress.lock_of(world["lea"], lesson(version, "Second")) is None


def finish_first(world):
    progress.complete_activity(world["lea"], world["reading"].pk)
    progress.submit_attempt(world["lea"], world["quiz"].pk, RIGHT)
    progress.complete_lesson(world["lea"], world["first"].pk)


def mark_first(world):
    marking.mark([world["enrollment"]], world["course"], [world["first"].pk], world["admin"])


class TestTheTickStays:
    def test_an_admin_marked_lesson_with_the_quiz_still_to_do(self, world):
        mark_first(world)
        v2 = publish(world)
        shown = migration.preview(world["enrollment"])
        assert shown["counts"]["lessons_open"] == 1 and shown["counts"]["lessons_reopened"] == 0
        move(world, v2)
        row = tick(world, v2)
        assert row.provisional is True and row.marked_by == world["admin"]
        assert second_is_open(world, v2)
        # Still only provisional: it counts as complete once the quiz is done.
        progress.submit_attempt(world["lea"], activity(v2, "Quiz").pk, RIGHT)
        progress.settle_lesson(world["lea"], lesson(v2))
        assert tick(world, v2).provisional is False

    def test_also_when_the_quiz_they_had_not_done_changed(self, world):
        mark_first(world)
        v2 = publish(world, configure("Quiz", pass_threshold=0.5))
        move(world, v2)
        assert tick(world, v2).provisional is True and second_is_open(world, v2)

    def test_a_quiz_that_gained_tries_is_no_new_work(self, world):
        Activity.objects.filter(pk=world["quiz"].pk).update(max_attempts=1)
        progress.complete_activity(world["lea"], world["reading"].pk)
        progress.submit_attempt(world["lea"], world["quiz"].pk, WRONG)  # out of tries: finished
        progress.complete_lesson(world["lea"], world["first"].pk)

        def edit(draft):
            Activity.objects.filter(pk=activity(draft, "Quiz").pk).update(max_attempts=2)

        v2 = publish(world, edit)
        move(world, v2)
        assert tick(world, v2).provisional is True and second_is_open(world, v2)


class TestTheTickGoes:
    """More to do than before: the lesson is not complete on the new version."""

    @pytest.mark.parametrize("marked", [False, True])
    def test_a_new_required_activity(self, world, marked):
        (mark_first if marked else finish_first)(world)

        def edit(draft):
            Activity.objects.create(
                content_node=lesson(draft),
                activity_type="reading",
                title="Extra",
                config={"source_url": "https://z.io"},
            )

        v2 = publish(world, edit)
        move(world, v2)
        assert tick(world, v2) is None and not second_is_open(world, v2)
        assert tick(world, world["version"]) is not None  # kept as history

    def test_a_changed_quiz_they_had_passed(self, world):
        finish_first(world)
        v2 = publish(world, configure("Quiz", pass_threshold=0.5))
        move(world, v2)
        assert tick(world, v2) is None

    def test_a_reading_replaced_by_another(self, world):
        mark_first(world)  # the reading was marked complete; the quiz was not done
        v2 = publish(world, configure("Read", source_url="https://other.io"))
        move(world, v2)
        assert tick(world, v2) is None


class TestSettingsThatDoNotMatter:
    def test_a_videos_credited_speed(self, world):
        ActivityProgress.objects.create(
            user=world["lea"],
            activity=world["video"],
            state="completed",
            started_at=timezone.now(),
            completed_at=timezone.now(),
        )
        v2 = publish(world, configure("Video", max_credited_rate=2))
        move(world, v2)
        row = ActivityProgress.objects.get(user=world["lea"])
        assert row.activity == activity(v2, "Video") and row.state == "completed"

    def test_a_readings_minutes(self, world):
        finish_first(world)
        v2 = publish(world, configure("Read", estimated_read_minutes=5))
        move(world, v2)
        assert tick(world, v2).provisional is False
        assert ActivityProgress.objects.get(activity=activity(v2, "Read")).state == "completed"

    @pytest.mark.parametrize(
        ("title", "change"),
        [
            ("Video", {"youtube_url": "https://youtu.be/T-l_LN_505Q"}),
            ("Video", {"completion_threshold": 0.5}),
            ("Read", {"source_url": "https://other.io"}),
            ("Quiz", {"pass_threshold": 0.5}),
        ],
    )
    def test_what_does_matter_is_still_a_change(self, world, title, change):
        v2 = publish(world, configure(title, **change))
        old, new = activity(world["version"], title), activity(v2, title)
        assert migration.fingerprint(old) != migration.fingerprint(new)
        assert migration.changed_fields(old, new) == list(change)


class TestTheBulkPreviewSaysWhatStaysBehind:
    def losses(self, world):
        reply = client_for(world["admin"]).post(
            reverse("console_api:enrollment-bulk-move"),
            {"enrollment_ids": [world["enrollment"].pk]},
            content_type="application/json",
        )
        assert reply.status_code == 200, reply.content
        return reply.json()["people"][0]["losses"]

    def test_nothing(self, world):
        finish_first(world)
        publish(world)
        assert self.losses(world) == {"redo": [], "removed": [], "lessons": []}

    def test_a_changed_quiz_and_the_lesson_it_reopens(self, world):
        finish_first(world)
        publish(world, configure("Quiz", pass_threshold=0.5))
        assert self.losses(world) == {"redo": ["Quiz"], "removed": [], "lessons": ["First"]}
        assert ActivityAttempt.objects.get().activity == world["quiz"]  # looking changes nothing

    def test_a_changed_quiz_they_had_not_started_is_no_loss(self, world):
        publish(world, configure("Quiz", pass_threshold=0.5))
        assert self.losses(world) == {"redo": [], "removed": [], "lessons": []}

    def test_something_removed(self, world):
        finish_first(world)
        publish(world, lambda draft: activity(draft, "Quiz").delete())
        assert self.losses(world) == {"redo": [], "removed": ["Quiz"], "lessons": []}

    def test_something_removed_that_they_had_not_started_is_no_loss(self, world):
        publish(world, lambda draft: activity(draft, "Quiz").delete())
        assert self.losses(world) == {"redo": [], "removed": [], "lessons": []}

    def test_someone_who_cannot_be_moved(self, world):
        assert self.losses(world) == {"redo": [], "removed": [], "lessons": []}
