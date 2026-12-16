"""Results Debug Lab reported before someone was enrolled (or moved to another version) count as
soon as they are: re-apply them after an enrollment or a version move is saved."""

from __future__ import annotations

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import DebugLabResult


def _later(user_id: int) -> None:
    def run() -> None:
        from django.contrib.auth import get_user_model

        from . import services

        user = get_user_model().objects.filter(pk=user_id).first()
        if user is not None:
            services.apply_completions(user)

    if DebugLabResult.objects.filter(user_id=user_id).exists():
        transaction.on_commit(run)


@receiver(post_save, sender="enrollment.Enrollment", dispatch_uid="debug_lab_after_enrollment")
def _after_enrollment(sender, instance, **kwargs) -> None:
    if instance.state == "active":
        _later(instance.user_id)


@receiver(post_save, sender="enrollment.VersionMove", dispatch_uid="debug_lab_after_move")
def _after_move(sender, instance, created: bool, **kwargs) -> None:
    if created:
        user_id = (
            type(instance)
            .objects.filter(pk=instance.pk)
            .values_list("enrollment__user_id", flat=True)
            .first()
        )
        if user_id:
            _later(user_id)
