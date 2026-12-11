"""What the API returns for a live session: the learner's view and the manager's view."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.urls import reverse

from apps.catalog.models import CourseVersion
from apps.media_pipeline.models import MediaAsset

from . import access
from .models import LiveSession, SessionMaterial


def course_titles(course_ids) -> dict[int, str]:
    """{course id: its newest version's title}."""
    out: dict[int, str] = {}
    for v in (
        CourseVersion.objects.filter(course_id__in=set(course_ids))
        .select_related("root_node", "course")
        .order_by("course_id", "version")
    ):
        out[v.course_id] = v.root_node.title if v.root_node else v.course.slug
    return out


def trainer(session: LiveSession) -> dict[str, Any] | None:
    if session.trainer is not None:
        u = session.trainer
        full = f"{u.first_name} {u.last_name}".strip()
        return {"id": u.pk, "name": full or u.email or u.username}
    if session.trainer_name:
        return {"id": None, "name": session.trainer_name}
    return None


def _material(m: SessionMaterial, *, manager: bool) -> dict[str, Any] | None:
    out: dict[str, Any] = {"id": m.pk, "kind": m.kind, "title": m.title, "when": m.when}
    if m.kind == SessionMaterial.Kind.LINK:
        out["url"] = m.url
        out["description"] = m.description
        return out
    if m.kind == SessionMaterial.Kind.ACTIVITY:
        # Learners get these from their course page, mapped to their own copy and with where
        # they stand (`progress.services`); anywhere else they are left out.
        if not manager:
            return None
        out["activity"] = m.activity_id
        out["activity_type"] = m.activity.activity_type if m.activity else None
        return out
    asset = m.media_asset
    ready = asset is not None and asset.status == MediaAsset.Status.READY
    if not ready and not manager:
        return None  # learners see ready recordings only
    if asset is not None:
        out["media_asset"] = asset.pk
        if ready:
            out["video_url"] = reverse("media_api:video", args=[asset.pk])
            out["poster_url"] = (
                reverse("media_api:poster", args=[asset.pk]) if asset.poster_path else None
            )
            out["duration_seconds"] = asset.duration_seconds
        if manager:
            out["status"] = asset.status
            out["error"] = asset.error
            out["retryable"] = asset.retryable
    return out


def materials(session: LiveSession, *, manager: bool) -> dict[str, list[dict[str, Any]]]:
    rows = sorted(session.materials.all(), key=lambda m: (m.order, m.pk))
    out: dict[str, list[dict[str, Any]]] = {"before": [], "after": []}
    for m in rows:
        shaped = _material(m, manager=manager)
        if shaped is not None:
            out[m.when].append(shaped)
    return out


def for_learner(session: LiveSession, now: datetime) -> dict[str, Any]:
    return {
        "id": session.pk,
        "title": session.title,
        "starts_at": session.starts_at,
        "ends_at": session.ends_at,
        "status": access.status(session, now),
        "trainer": trainer(session),
        "module_id": session.module_id,
        "join_url": session.join_url if access.join_open(session, now) else None,
        **materials(session, manager=False),
    }


def for_manager(
    session: LiveSession,
    groups: list[dict[str, Any]],
    now: datetime,
    course_title: str,
    *,
    user,
    detail: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": session.pk,
        "title": session.title,
        "course": {"id": session.course_id, "title": course_title},
        "module": None
        if session.module is None
        else {"id": session.module_id, "title": session.module.title},
        "starts_at": session.starts_at,
        "ends_at": session.ends_at,
        "status": access.status(session, now),
        "trainer": trainer(session),
        "groups": groups,
        "join_url": session.join_url,
        "can_edit": access.can_manage(user, session),
        "can_delete": access.is_admin(user),
    }
    if detail:
        out.update(materials(session, manager=True))
    else:
        out["materials_count"] = len(session.materials.all())
    return out
