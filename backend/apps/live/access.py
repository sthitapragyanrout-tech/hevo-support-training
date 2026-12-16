"""Who sees a live session, and who may manage one: the rules in one place.

Seeing (learners): an ACTIVE enrollment on the session's course, whose group is one of the
session's groups (or the session names none), and the session isn't switched off for them. The
session's module only places it on the page; it never decides who sees it.

Managing: anyone holding `live.manage_sessions` who is an admin, or who is the session's
trainer. Checked on every request, and again under the session lock in writes. Managing never
gives learner access.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from django.db.models import Exists, OuterRef, Prefetch, Subquery

from apps.accounts.rbac import can
from apps.enrollment.models import Enrollment

from .models import LiveSession, SessionExclusion, SessionGroup, SessionMaterial

ADMIN = "catalog.publish_courseversion"
MANAGE = "live.manage_sessions"

ACTIVE = Enrollment.State.ACTIVE


def is_admin(user) -> bool:
    return bool(getattr(user, "is_active", False)) and can(user, ADMIN)


def can_manage(user, session: LiveSession) -> bool:
    if not getattr(user, "is_active", False) or not can(user, MANAGE):
        return False
    return is_admin(user) or session.trainer_id == user.pk


# ------------------------------------------------------------------------------- seeing


def groups_of(session_ids: Iterable[int]) -> dict[int, set[int]]:
    """{session id: its group ids} (missing: no groups, so everyone)."""
    out: dict[int, set[int]] = defaultdict(set)
    for sid, pid in SessionGroup.objects.filter(session_id__in=list(session_ids)).values_list(
        "session_id", "program_id"
    ):
        out[sid].add(pid)
    return out


def switched_off(enrollment_ids: Iterable[int]) -> dict[int, set[int]]:
    """{enrollment id: the session ids switched off for them}."""
    out: dict[int, set[int]] = defaultdict(set)
    for eid, sid in SessionExclusion.objects.filter(
        enrollment_id__in=list(enrollment_ids)
    ).values_list("enrollment_id", "session_id"):
        out[eid].add(sid)
    return out


def in_group(program_id: int | None, groups: set[int]) -> bool:
    return not groups or program_id in groups


def sees(enrollment: Enrollment, session_id: int, groups: set[int], off: set[int]) -> bool:
    return (
        enrollment.state == ACTIVE
        and in_group(enrollment.program_id, groups)
        and session_id not in off
    )


def active_enrollment(user, course_id: int) -> Enrollment | None:
    if not getattr(user, "is_authenticated", False):
        return None
    return Enrollment.objects.filter(user=user, course_id=course_id, state=ACTIVE).first()


def visible_sessions(enrollment: Enrollment | None) -> list[LiveSession]:
    """The course's sessions this enrollment sees, in time order."""
    if enrollment is None or enrollment.state != ACTIVE:
        return []
    sessions = list(
        LiveSession.objects.filter(course_id=enrollment.course_id)
        .select_related("trainer", "module")
        .prefetch_related("materials__media_asset")
    )
    groups = groups_of(s.pk for s in sessions)
    off = switched_off([enrollment.pk])[enrollment.pk]
    return [s for s in sessions if sees(enrollment, s.pk, groups[s.pk], off)]


def visible_for(user, version) -> list[LiveSession]:
    """The sessions on this version's course that the learner sees through their active
    enrollment on this version, in time order. One query for the sessions (who sees them is
    worked out in the same query), and one for their materials when there are any sessions."""
    if not getattr(user, "is_authenticated", False):
        return []
    from apps.progress import batch

    many = batch.current()
    enrollment = many.enrollment(user.pk, version.pk) if many is not None else None
    if enrollment is not None:  # the Dashboard: the course's sessions once, then each learner's
        assert many is not None
        sessions, groups_by = many.shared(
            ("live_sessions", version.course_id), lambda: _course_sessions(version.course_id)
        )
        off = many.get("sessions_off", enrollment.pk, frozenset())
        return [s for s in sessions if sees(enrollment, s.pk, groups_by[s.pk], off)]
    active = Enrollment.objects.filter(user=user, version=version, state=ACTIVE)
    groups = SessionGroup.objects.filter(session=OuterRef("pk"))
    return list(
        LiveSession.objects.filter(course_id=version.course_id)
        .filter(Exists(active))
        # Their group is one of the session's groups, or the session names none ...
        .filter(
            ~Exists(groups)
            | Exists(groups.filter(program_id=Subquery(active.values("program_id")[:1])))
        )
        # ... and it isn't switched off for them.
        .exclude(
            Exists(SessionExclusion.objects.filter(session=OuterRef("pk"), enrollment__in=active))
        )
        .select_related("trainer")
        .prefetch_related(
            Prefetch("materials", queryset=SessionMaterial.objects.select_related("media_asset"))
        )
    )


def _course_sessions(course_id: int) -> tuple[list[LiveSession], dict[int, set[int]]]:
    sessions = list(
        LiveSession.objects.filter(course_id=course_id)
        .select_related("trainer")
        .prefetch_related(
            Prefetch("materials", queryset=SessionMaterial.objects.select_related("media_asset"))
        )
    )
    return sessions, groups_of(s.pk for s in sessions) if sessions else defaultdict(set)


def spots(enrollment: Enrollment) -> list[tuple[int, int | None, datetime]]:
    """(id, module first copy, start) of the sessions this enrollment sees: what places them in
    the weeks. One query when the course has none."""
    rows = list(
        LiveSession.objects.filter(course_id=enrollment.course_id).values_list(
            "pk", "module_id", "starts_at"
        )
    )
    if not rows or enrollment.state != ACTIVE:
        return []
    groups = groups_of(r[0] for r in rows)
    off = switched_off([enrollment.pk])[enrollment.pk]
    return [r for r in rows if sees(enrollment, r[0], groups[r[0]], off)]


def can_see(user, session: LiveSession) -> bool:
    enrollment = active_enrollment(user, session.course_id)
    if enrollment is None:
        return False
    groups = groups_of([session.pk])[session.pk]
    off = switched_off([enrollment.pk])[enrollment.pk]
    return sees(enrollment, session.pk, groups, off)


def audience(course_id: int, session_id: int | None, groups: set[int]) -> list[int]:
    """Active enrollments on the course that would see a session with these groups."""
    rows = Enrollment.objects.filter(course_id=course_id, state=ACTIVE)
    if groups:
        rows = rows.filter(program_id__in=groups)
    if session_id is not None:
        rows = rows.exclude(session_exclusions__session_id=session_id)
    return list(rows.order_by("pk").values_list("pk", flat=True))


def can_view_recording(user, asset) -> bool:
    """A ready recording on a session they see or manage (any one, if it's on several)."""
    from apps.media_pipeline.models import MediaAsset

    if asset.status != MediaAsset.Status.READY:
        return False
    sessions = {
        m.session
        for m in SessionMaterial.objects.filter(
            media_asset=asset, kind=SessionMaterial.Kind.VIDEO
        ).select_related("session")
    }
    return any(can_manage(user, s) or can_see(user, s) for s in sessions)


# --------------------------------------------------------------------------- time


def status(session: LiveSession, now: datetime) -> str:
    if now < session.starts_at:
        return "upcoming"
    if now < session.ends_at:
        return "in_progress"
    return "ended"


def join_open(session: LiveSession, now: datetime) -> bool:
    return bool(session.join_url) and now < session.ends_at


# ------------------------------------------------------------- a learner's group change


def group_change(enrollment: Enrollment, program_id: int | None) -> dict[str, Any]:
    """For the learner group-change preview (`enrollment.impact.change_group`): the sessions
    they would gain and lose, and the ones switched off for them that stay off."""
    sessions = list(LiveSession.objects.filter(course_id=enrollment.course_id))
    groups = groups_of(s.pk for s in sessions)
    off = switched_off([enrollment.pk])[enrollment.pk]
    rows: dict[str, list[dict[str, Any]]] = {"gaining": [], "losing": [], "kept_off": []}
    for s in sessions:
        before = in_group(enrollment.program_id, groups[s.pk])
        after = in_group(program_id, groups[s.pk])
        item = {"id": s.pk, "title": s.title}
        if s.pk in off:
            if after:  # would be visible to them if it were switched on
                rows["kept_off"].append(item)
        elif after and not before:
            rows["gaining"].append(item)
        elif before and not after:
            rows["losing"].append(item)
    inputs = [
        sorted((s.pk, sorted(groups[s.pk])) for s in sessions),
        sorted(off),
    ]
    return {"rows": rows, "inputs": inputs}
