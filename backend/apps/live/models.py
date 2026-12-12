"""Live sessions: a trainer-led call on a course, with links before and after, and recordings.

Who sees a session (`access.can_see`): someone with an ACTIVE enrollment on the course, whose
group is one of the session's groups (or the session has none), and for whom it isn't switched
off (`SessionExclusion`). The module a session belongs to only places it on the course page; it
never decides who sees it. Sessions never count towards progress, completion or certificates.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class LiveSession(models.Model):
    course = models.ForeignKey(
        "catalog.Course", on_delete=models.PROTECT, related_name="live_sessions"
    )
    # A first copy (like every module setting), so it survives new versions. Placement only.
    module = models.ForeignKey(
        "catalog.ContentNode", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    title = models.CharField(max_length=200)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    trainer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="live_sessions_led",
    )
    # A guest trainer without an account (admins only), shown instead of `trainer`.
    trainer_name = models.CharField(max_length=200, blank=True)
    join_url = models.URLField(max_length=2000, blank=True)
    groups = models.ManyToManyField(
        "enrollment.Program", through="SessionGroup", related_name="+", blank=True
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "ends_at", "id"]
        constraints = [
            models.CheckConstraint(  # type: ignore[call-arg]  # Django 5.0: `check`
                check=Q(ends_at__gt=F("starts_at")), name="live_ends_after_start"
            )
        ]
        indexes = [models.Index(fields=["course", "starts_at"], name="live_course_starts")]
        permissions = [
            ("manage_sessions", "Can schedule live sessions and manage their materials"),
        ]

    def __str__(self) -> str:
        return self.title


class SessionGroup(models.Model):
    """The session is for this group. A session with none is for everyone on the course."""

    session = models.ForeignKey(LiveSession, on_delete=models.CASCADE, related_name="group_links")
    # PROTECT: deleting a group a session names would silently open the session to everyone.
    program = models.ForeignKey("enrollment.Program", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "program"], name="uniq_session_group")
        ]


class SessionMaterial(models.Model):
    class When(models.TextChoices):
        BEFORE = "before", "Before"
        AFTER = "after", "After"

    class Kind(models.TextChoices):
        LINK = "link", "Link"
        VIDEO = "video", "Recording"
        # A quiz or a mentor-rated activity of the session's course, under After.
        ACTIVITY = "activity", "Activity"

    session = models.ForeignKey(LiveSession, on_delete=models.CASCADE, related_name="materials")
    when = models.CharField(max_length=8, choices=When.choices)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    title = models.CharField(max_length=200)
    url = models.URLField(max_length=2000, blank=True)
    # PROTECT: assets are never deleted with a session (another session or a lesson may play it).
    media_asset = models.ForeignKey(
        "media_pipeline.MediaAsset",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The activity's first copy: each learner is linked to the copy in their own version (the
    # one whose chain of `origin`s leads back here), or not at all when their version has none.
    # PROTECT: Studio deletes the link (with an audit row) before it deletes the activity.
    activity = models.ForeignKey(
        "catalog.Activity",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="session_links",
    )
    # A line under an external link ("Fill in the feedback form").
    description = models.CharField(max_length=500, blank=True, default="")
    # Not unique (a swap would trip it mid-way); ties break by id.
    order = models.PositiveIntegerField(default=0)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["when", "order", "id"]
        constraints = [
            models.CheckConstraint(  # type: ignore[call-arg]  # Django 5.0: `check`
                check=(
                    Q(kind="link", media_asset__isnull=True, activity__isnull=True) & ~Q(url="")
                    | Q(
                        kind="video",
                        media_asset__isnull=False,
                        activity__isnull=True,
                        url="",
                        when="after",
                    )
                    | Q(
                        kind="activity",
                        activity__isnull=False,
                        media_asset__isnull=True,
                        url="",
                        when="after",
                    )
                ),
                name="live_material_shape_v2",
            )
        ]


class SessionExclusion(models.Model):
    """This session is switched off for this one person, whatever their group."""

    enrollment = models.ForeignKey(
        "enrollment.Enrollment", on_delete=models.CASCADE, related_name="session_exclusions"
    )
    session = models.ForeignKey(LiveSession, on_delete=models.CASCADE, related_name="exclusions")
    set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    set_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["enrollment", "session"], name="uniq_session_exclusion")
        ]
