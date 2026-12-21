"""
What a learner has done — deliberately small: one row per (learner, activity)
and one per (learner, lesson). Module and course progress are *derived* from
lesson completion, never stored, so they can't drift.

Rows point at nodes/activities of a specific published version. Until
enrollments pin learners to a version, a newly published version therefore
starts fresh. (An xAPI-shaped statement store can be back-filled from these
timestamps later.)
"""

from django.conf import settings
from django.db import models


class ActivityProgress(models.Model):
    class State(models.TextChoices):
        STARTED = "started", "Started"
        COMPLETED = "completed", "Completed"
        # A scored activity whose attempts are all used without a pass: it
        # no longer blocks the lesson, and every score stays on record.
        EXHAUSTED = "exhausted", "Finished, not passed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activity_progress"
    )
    activity = models.ForeignKey(
        "catalog.Activity", on_delete=models.CASCADE, related_name="progress"
    )
    state = models.CharField(max_length=16, choices=State.choices, default=State.STARTED)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    # The quiz attempt under way: when the learner pressed Start and whether the quiz was in exam
    # mode then. Set by `start_activity(attempt=True)`, read and cleared by `submit_attempt`, so
    # the setting is fixed for the whole attempt.
    run_started_at = models.DateTimeField(null=True, blank=True)
    run_exam_mode = models.BooleanField(default=False)
    # A scheduled quiz's attempt in progress (`progress.runs`): its server-held deadline (null for
    # an untimed one), the answers and exam-mode report autosaved so far, and when they were
    # saved. All cleared when the attempt is submitted or finalised.
    run_deadline = models.DateTimeField(null=True, blank=True)
    run_answers = models.JSONField(default=list, blank=True)
    run_session = models.JSONField(default=dict, blank=True)
    run_saved_at = models.DateTimeField(null=True, blank=True)
    # An admin let this learner start a scheduled quiz outside its window, until this time.
    unlocked_until = models.DateTimeField(null=True, blank=True)
    # An admin paused the attempt in progress at this time: the clock is stopped and the learner
    # can't answer until it is resumed (which moves the deadline on by the time paused).
    run_paused_at = models.DateTimeField(null=True, blank=True)
    # Why it is paused: an admin paused this learner's attempt, or the quiz was hidden from
    # learners (`QuizVisibility.Mode.MANUAL`), which pauses every attempt in progress. Showing the
    # quiz again resumes only the attempts the hiding paused.
    run_pause_reason = models.CharField(
        max_length=8,
        blank=True,
        default="",
        choices=[("", "Not paused"), ("admin", "Paused by an admin"), ("hidden", "Quiz hidden")],
    )
    # How the last attempt ended, so the learner's screen (and a later visit) can say so:
    # {"how": "submitted" | "time_up" | "ended" | "withdrawn", "at"}. Cleared on the next start.
    run_last_end = models.JSONField(null=True, blank=True)
    # An admin marked it complete for the learner (`progress.marking`), for example a video that
    # can't play in the tool. Null: the learner finished it themselves. Cleared if it is reopened.
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "activity"], name="uniq_activity_progress")
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.activity} · {self.state}"


class ActivityAttempt(models.Model):
    """One scored try at an activity (a quiz submission). Generic on purpose:
    any scored type records the same shape, and an xAPI statement store can be
    back-filled from these rows. `details` holds the per-item verdicts only —
    never an answer key."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activity_attempts"
    )
    activity = models.ForeignKey(
        "catalog.Activity", on_delete=models.CASCADE, related_name="attempts"
    )
    number = models.PositiveIntegerField()
    answers = models.JSONField(default=list)
    details = models.JSONField(default=list)
    score = models.FloatField()
    passed = models.BooleanField()
    submitted_at = models.DateTimeField()
    # Exam mode (see `activities.quiz.exam_mode`): how often the learner left the quiz and for how
    # long. Null when not recorded; `exam_mode` with a null count means the browser didn't report
    # it. Only people with `view_integrity` ever see these.
    exam_mode = models.BooleanField(default=False)
    left_count = models.PositiveIntegerField(null=True, blank=True)
    away_seconds = models.PositiveIntegerField(null=True, blank=True)
    # Each counted trip away: {kind: "tab" | "window", seconds, question (1-based or null)}.
    away_trips = models.JSONField(default=list, blank=True)
    # A scheduled quiz's attempt: how many times the learner reopened it while it was running (a
    # page reload, another device, or closing and continuing). Null for other attempts.
    reopen_count = models.PositiveIntegerField(null=True, blank=True)
    # A scheduled quiz's attempt: when it started, and how it ended ("learner" submitted it,
    # "time_up" when the deadline passed, or "admin" ended it). Blank for other attempts.
    started_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=10, blank=True)
    # A scheduled quiz's result is held from the learner until an admin publishes it
    # (`progress.release`). Null: not published (or not a held quiz).
    results_published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["activity_id", "number"]
        permissions = [
            ("view_results", "Can view learners' results"),
            ("manage_attempts", "Can reset a learner's quiz attempts"),
            ("view_integrity", "Can see how often a learner left an exam-mode quiz"),
            ("manage_exams", "Can unlock a scheduled quiz for a learner or extend their time"),
            ("mark_complete", "Can mark a lesson complete for learners"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "activity", "number"], name="uniq_activity_attempt_number"
            )
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.activity} · attempt {self.number}"


class LessonCompletion(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="lesson_completions"
    )
    node = models.ForeignKey(
        "catalog.ContentNode", on_delete=models.CASCADE, related_name="completions"
    )
    completed_at = models.DateTimeField()
    # The learner may move on, but something in this lesson still awaits a pass (a mentor's
    # rating of work they handed in). It opens the next lesson; it is not counted as complete
    # anywhere until it settles.
    provisional = models.BooleanField(default=False)
    # An admin marked the lesson complete for the learner (`progress.marking`). Null: they did.
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "node"], name="uniq_lesson_completion")
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.node}"


class VideoWatch(models.Model):
    """How much of a video one learner has *verifiably* watched.

    `ranges` is the server's own record of credited coverage (merged, sorted),
    grown only by what real elapsed time allows (see `progress/watch.py`); the
    browser never says "completed" — the server decides, from this. One row per
    (learner, video activity), locked while a heartbeat is applied so parallel
    tabs and racing requests can't double-count.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="video_watches"
    )
    activity = models.ForeignKey(
        "catalog.Activity", on_delete=models.CASCADE, related_name="watches"
    )
    ranges = models.JSONField(default=list)
    duration = models.FloatField(default=0)
    credited_seconds = models.FloatField(default=0)
    last_position = models.FloatField(default=0)

    # The credit bucket: refilled by *server* time, drained by credited seconds.
    budget = models.FloatField(default=0)
    budget_at = models.DateTimeField(null=True, blank=True)

    # Heartbeat bookkeeping (idempotency, replay and concurrency detection).
    session_id = models.UUIDField(null=True, blank=True)
    last_seq = models.BigIntegerField(default=-1)
    last_reply = models.JSONField(default=dict)
    heartbeats = models.PositiveIntegerField(default=0)
    first_heartbeat_at = models.DateTimeField(null=True, blank=True)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)

    # What was refused or looks unusual — for trainers, never for blocking.
    rejected_seconds = models.FloatField(default=0)
    hidden_seconds = models.FloatField(default=0)
    fast_heartbeats = models.PositiveIntegerField(default=0)
    # The most credit any single heartbeat earned (an honest player's is ~15 s).
    longest_credit = models.FloatField(default=0)
    session_overlaps = models.PositiveIntegerField(default=0)
    needs_review = models.BooleanField(default=False)
    review_reasons = models.JSONField(default=list)
    # "verified" = our own player and file; "best_effort" = an embedded player.
    fidelity = models.CharField(max_length=16, default="verified")

    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "activity"], name="uniq_video_watch")
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.activity} · {self.credited_seconds:.0f}s"


class ModuleWeek(models.Model):
    """Which week of a course's weekly schedule a module opens in, set by an admin on the
    course's page. Like `QuizSchedule` it lives outside the course version, so it applies to
    every version at once with no publishing: `module` is the first copy of the module, the one
    later versions' copies lead back to through `ContentNode.origin` (see `progress.weeks`).
    A course with no rows has no schedule."""

    module = models.OneToOneField(
        "catalog.ContentNode", on_delete=models.CASCADE, related_name="schedule_week"
    )
    week = models.PositiveSmallIntegerField()
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Week {self.week} · {self.module}"


class QuizVisibility(models.Model):
    """Whether learners see a quiz (every version of it: `quiz` is its first copy, as for
    `QuizSchedule`). No row: shown. See `progress.visibility` and `progress.concealed`.

    * `until_open`: a surprise test. Hidden until `show_hours_before` hours before it opens (its
      opening time as it stands now, from the schedule or the quiz's settings); with no opening
      time, until one is set. A learner who has opened it, been let in early or attempted it
      sees it all along.
    * `manual`: hidden by an admin until they show it. A learner who has attempted it still sees
      it and their results, but can't start, carry on with or submit an attempt; attempts in
      progress are paused (`ActivityProgress.run_pause_reason`). Everyone else sees nothing.
    """

    class Mode(models.TextChoices):
        SHOWN = "shown", "Shown"
        UNTIL_OPEN = "until_open", "Hidden until it opens"
        MANUAL = "manual", "Hidden by an admin"

    quiz = models.OneToOneField(
        "catalog.Activity", on_delete=models.CASCADE, related_name="visibility"
    )
    mode = models.CharField(max_length=12, choices=Mode.choices, default=Mode.SHOWN)
    show_hours_before = models.PositiveSmallIntegerField(default=0)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.get_mode_display()} · {self.quiz}"


class QuizSchedule(models.Model):
    """When a scheduled quiz opens and closes, and its time limit, as set by an admin on the
    quiz's results page. It replaces the times in the quiz's settings (which live in the course
    version and can't change once published) for every learner, whichever version they are on:
    `quiz` is the first copy of the quiz, the one every later version's copy leads back to through
    `Activity.origin` (see `progress.schedules`)."""

    quiz = models.OneToOneField(
        "catalog.Activity", on_delete=models.CASCADE, related_name="exam_schedule"
    )
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True)
    # A surprise test: learners don't see the quiz at all (not in the course, not in their
    # progress) until `show_hours_before` hours before it opens; with no opening time, until an
    # admin sets one. Someone who has started it, or been let in early, always sees it.
    hidden_until_open = models.BooleanField(default=False)
    show_hours_before = models.PositiveSmallIntegerField(default=0)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Schedule · {self.quiz}"
