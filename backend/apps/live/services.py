"""Scheduling live sessions, choosing who sees them, and their materials and recordings.

Lock order (`apps.lockorder`): a change to who sees a session or where it sits in the weeks
(create, edit, delete, groups, one person's switch-off) takes the course, then the affected
enrollments (to `freeze` their weeks first: sessions decide whether a week is shown), then the
session. Materials and recordings only take the session, except an activity link, which takes
the course first (Studio deletes activities under the course lock and removes their links).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts.rbac import can
from apps.audit import services as audit
from apps.catalog.models import Activity, ContentNode, Course, CourseVersion
from apps.enrollment import impact, rules
from apps.enrollment import locks as enrollment_locks
from apps.enrollment.models import Enrollment, Program, ProgramCourse
from apps.media_pipeline import services as media
from apps.media_pipeline.models import MediaAsset
from apps.progress import weeks

from . import access, locks
from .errors import LiveError
from .models import LiveSession, SessionExclusion, SessionGroup, SessionMaterial

log = logging.getLogger(__name__)
User = get_user_model()

MAX_URL = 2000
MAX_DESCRIPTION = 500
#: What a session can link to under After: a quiz, or a mentor-rated activity (its hand-in).
LINKABLE_TYPES = ("mcq", "manual_sim")


def _name(user) -> str:
    full = f"{user.first_name} {user.last_name}".strip()
    return full or user.email or user.username


# ------------------------------------------------------------------------------ checks


def parse_time(value: Any, label: str) -> datetime:
    """ISO 8601 with an offset; a time without one would depend on the server's zone."""
    parsed = parse_datetime(value.strip()) if isinstance(value, str) else None
    if parsed is None:
        raise LiveError(f"Give the {label} as a date and time.")
    if parsed.tzinfo is None:
        raise LiveError(f"Give the {label} with its time zone (for example +05:30).")
    return parsed


def clean_url(value: Any, *, required: bool, label: str = "link") -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        if required:
            raise LiveError(f"Add the {label}.")
        return ""
    if len(text) > MAX_URL:
        raise LiveError(f"That {label} is too long.")
    try:
        parts = urlsplit(text)
    except ValueError:
        raise LiveError(f"That {label} isn’t a web address.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LiveError(f"The {label} must start with http:// or https://.")
    if parts.username or parts.password:
        raise LiveError(f"The {label} can’t contain a user name or password.")
    if any(c.isspace() for c in text):
        raise LiveError(f"That {label} isn’t a web address.")
    return text


def clean_description(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LiveError("The description must be text.")
    text = value.strip()
    if len(text) > MAX_DESCRIPTION:
        raise LiveError(f"Keep the description to {MAX_DESCRIPTION} characters.")
    return text


def clean_title(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        raise LiveError("Give it a title.")
    return text[:200]


def _ids(value: Any, label: str) -> list[int]:
    if not isinstance(value, list) or not all(
        isinstance(v, int) and not isinstance(v, bool) for v in value
    ):
        raise LiveError(f"{label} must be a list of ids.")
    if len(set(value)) != len(value):
        raise LiveError(f"{label} has the same one twice.")
    return value


def check_groups(
    course: Course, value: Any, *, keep: frozenset[int] | set[int] = frozenset()
) -> list[int]:
    """Groups must exist; a newly named group must include the course. One kept from before
    stays even if the course was since taken out of it (shown as no longer linked)."""
    ids = _ids(value, "Groups")
    found = dict(Program.objects.filter(pk__in=ids).values_list("pk", "name"))
    if len(found) != len(ids):
        raise LiveError("One of those groups doesn’t exist.")
    linked = set(
        ProgramCourse.objects.filter(course=course, program_id__in=ids).values_list(
            "program_id", flat=True
        )
    )
    for pid in ids:
        if pid not in linked and pid not in keep:
            raise LiveError(f"{found[pid]} doesn’t include this course. Add it under Groups first.")
    return sorted(ids)


def check_module(course: Course, value: Any) -> int | None:
    """A module of the course, stored as its first copy (it survives new versions)."""
    if value in (None, ""):
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise LiveError("Choose a module of this course.")
    node = ContentNode.objects.filter(
        pk=value, kind=ContentNode.Kind.SEGMENT, course_version__course=course
    ).first()
    if node is None:
        raise LiveError("Choose a module of this course.")
    return rules.roots([node.pk])[node.pk]


def check_trainer(value: Any):
    if not isinstance(value, int) or isinstance(value, bool):
        raise LiveError("Choose a trainer.")
    user = User.objects.filter(pk=value, is_active=True).first()
    if user is None or not can(user, access.MANAGE):
        raise LiveError("That person can’t run live sessions.")
    return user


def _times(starts: datetime, ends: datetime) -> None:
    if ends <= starts:
        raise LiveError("The session must end after it starts.")


# --------------------------------------------------------------------------- freezing


def _freeze(enrollment_ids: list[int]) -> None:
    """Sessions decide which weeks a learner sees: note what is open first (level 2)."""
    if enrollment_ids:
        weeks.freeze(enrollment_locks.enrollments(enrollment_ids))


# ------------------------------------------------------------------------- sessions


def create_session(request, data: dict[str, Any]) -> LiveSession:
    user = request.user
    course_id = data.get("course_id")
    if not isinstance(course_id, int) or isinstance(course_id, bool):
        raise LiveError("Choose a course.")
    with transaction.atomic():
        enrollment_locks.course(course_id)
        course = Course.objects.filter(pk=course_id).first()
        if course is None:
            raise LiveError("Choose a course.", 404)
        if course.archived_at is not None:
            raise LiveError("That course is archived.")
        title = clean_title(data.get("title"))
        starts = parse_time(data.get("starts_at"), "start")
        ends = parse_time(data.get("ends_at"), "end")
        _times(starts, ends)
        module_id = check_module(course, data.get("module_id"))
        join_url = clean_url(data.get("join_url"), required=False, label="join link")
        groups = check_groups(course, data.get("group_ids", []))
        trainer, trainer_name = user, ""
        if access.is_admin(user):
            if data.get("trainer_id") not in (None, ""):
                trainer = check_trainer(data.get("trainer_id"))
            elif isinstance(data.get("trainer_name"), str) and data["trainer_name"].strip():
                trainer, trainer_name = None, data["trainer_name"].strip()[:200]
        _freeze(access.audience(course.pk, None, set(groups)))
        session = LiveSession.objects.create(
            course=course,
            module_id=module_id,
            title=title,
            starts_at=starts,
            ends_at=ends,
            trainer=trainer,
            trainer_name=trainer_name,
            join_url=join_url,
            created_by=user,
        )
        SessionGroup.objects.bulk_create(
            SessionGroup(session=session, program_id=p) for p in groups
        )
        audit.record(
            request,
            "live.session_created",
            target_type="live_session",
            target_id=session.pk,
            target_label=title,
            changes={"course": course.pk, "groups": groups, "starts_at": starts.isoformat()},
        )
    return session


_AUDITED = ("title", "starts_at", "ends_at", "module_id", "join_url", "trainer_id", "trainer_name")


def update_session(request, session_id: int, data: dict[str, Any]) -> LiveSession:
    user = request.user
    if "group_ids" in data:
        raise LiveError("Change the groups with the groups endpoint (it shows who is affected).")
    trainer_change = "trainer_id" in data or "trainer_name" in data
    if trainer_change and not access.is_admin(user):
        raise LiveError("Only an admin can change the trainer.", 403)
    found = LiveSession.objects.filter(pk=session_id).first()
    if found is None:
        raise LiveError("Not found.", 404)
    with transaction.atomic():
        enrollment_locks.course(found.course_id)
        groups = access.groups_of([session_id])[session_id]
        _freeze(access.audience(found.course_id, session_id, groups))
        try:
            session = locks.session(session_id)
        except LiveSession.DoesNotExist:
            raise LiveError("Not found.", 404) from None
        if not access.can_manage(user, session):
            raise LiveError("Not found.", 404)
        before = {f: str(getattr(session, f)) for f in _AUDITED}
        course = session.course
        if "title" in data:
            session.title = clean_title(data["title"])
        if "starts_at" in data:
            session.starts_at = parse_time(data["starts_at"], "start")
        if "ends_at" in data:
            session.ends_at = parse_time(data["ends_at"], "end")
        _times(session.starts_at, session.ends_at)
        if "module_id" in data:
            session.module_id = check_module(course, data["module_id"])
        if "join_url" in data:
            session.join_url = clean_url(data["join_url"], required=False, label="join link")
        if trainer_change:
            if data.get("trainer_id") not in (None, ""):
                session.trainer, session.trainer_name = check_trainer(data["trainer_id"]), ""
            else:
                name = data.get("trainer_name")
                session.trainer = None
                session.trainer_name = name.strip()[:200] if isinstance(name, str) else ""
        session.save()
        after = {f: str(getattr(session, f)) for f in before}
        diff = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
        if diff:
            audit.record(
                request,
                "live.session_trainer_changed"
                if set(diff) <= {"trainer_id", "trainer_name"}
                else "live.session_changed",
                target_type="live_session",
                target_id=session.pk,
                target_label=session.title,
                changes=diff,
            )
    return session


def delete_session(request, session_id: int) -> None:
    """Cancelling is deleting (v1). Materials, groups and switch-offs go with it; recordings'
    videos are kept (another session or lesson may play them)."""
    if not access.is_admin(request.user):
        raise LiveError("Only an admin can delete a session.", 403)
    found = LiveSession.objects.filter(pk=session_id).first()
    if found is None:
        raise LiveError("Not found.", 404)
    with transaction.atomic():
        enrollment_locks.course(found.course_id)
        groups = access.groups_of([session_id])[session_id]
        _freeze(access.audience(found.course_id, session_id, groups))
        try:
            session = locks.session(session_id)
        except LiveSession.DoesNotExist:
            raise LiveError("Not found.", 404) from None
        title = session.title
        session.delete()
        audit.record(
            request,
            "live.session_deleted",
            target_type="live_session",
            target_id=session_id,
            target_label=title,
        )


# --------------------------------------------------------------------- session groups


def _person(e: Enrollment, names: dict[int, str]) -> dict[str, Any]:
    return {
        "enrollment_id": e.pk,
        "name": _name(e.user),
        "email": e.user.email,
        "group": names.get(e.program_id) if e.program_id else None,
    }


def group_preview(session: LiveSession, current: list[int], wanted: list[int]) -> dict[str, Any]:
    rows = list(
        Enrollment.objects.filter(course_id=session.course_id, state=Enrollment.State.ACTIVE)
        .select_related("user")
        .order_by("pk")
    )
    off_ids = set(
        SessionExclusion.objects.filter(session=session).values_list("enrollment_id", flat=True)
    )
    names = dict(Program.objects.filter(pk__in={*current, *wanted}).values_list("pk", "name"))
    names.update(
        Program.objects.filter(pk__in={e.program_id for e in rows if e.program_id}).values_list(
            "pk", "name"
        )
    )
    recordings = SessionMaterial.objects.filter(
        session=session, kind=SessionMaterial.Kind.VIDEO
    ).count()
    past = timezone.now() >= session.ends_at
    gaining, losing, kept_off, unaffected = [], [], [], 0
    for e in rows:
        before = access.in_group(e.program_id, set(current))
        after = access.in_group(e.program_id, set(wanted))
        if e.pk in off_ids:
            if before != after:
                kept_off.append(_person(e, names))
            else:
                unaffected += 1
        elif after and not before:
            gaining.append(_person(e, names))
        elif before and not after:
            losing.append({**_person(e, names), "past": past, "recordings": recordings})
        else:
            unaffected += 1
    shown = {
        "gaining": gaining,
        "losing": losing,
        "kept_off": kept_off,
        "unaffected_count": unaffected,
    }
    links = sorted(
        ProgramCourse.objects.filter(
            course_id=session.course_id, program_id__in={*current, *wanted}
        ).values_list("program_id", flat=True)
    )
    inputs = [
        wanted,
        current,
        session.updated_at.isoformat(),
        [(e.pk, e.state, e.program_id) for e in rows],
        sorted(off_ids),
        links,
    ]
    return {**shown, "impact_token": impact.token_of(inputs, shown)}


def change_groups(request, session_id: int, value: Any, token: Any) -> dict[str, Any]:
    """Without a token: who gains, loses or stays switched off. With the token of the preview
    the admin saw: save it, unless anything in it changed meanwhile (`impact.Stale`)."""
    found = LiveSession.objects.filter(pk=session_id).first()
    if found is None:
        raise LiveError("Not found.", 404)
    with transaction.atomic():
        enrollment_locks.course(found.course_id)
        session = LiveSession.objects.filter(pk=session_id).select_related("course").first()
        if session is None:
            raise LiveError("Not found.", 404)
        if not access.can_manage(request.user, session):
            raise LiveError("Not found.", 404)
        current = sorted(access.groups_of([session_id])[session_id])
        wanted = check_groups(session.course, value, keep=set(current))
        preview = group_preview(session, current, wanted)
        if not impact._decide(preview, token):
            return {"preview": preview}
        changed = [p["enrollment_id"] for p in (*preview["gaining"], *preview["losing"])]
        _freeze(sorted(changed))
        locks.session(session_id)
        SessionGroup.objects.filter(session_id=session_id).exclude(program_id__in=wanted).delete()
        SessionGroup.objects.bulk_create(
            SessionGroup(session_id=session_id, program_id=p) for p in wanted if p not in current
        )
        LiveSession.objects.filter(pk=session_id).update(updated_at=timezone.now())
        audit.record(
            request,
            "live.session_changed",
            target_type="live_session",
            target_id=session_id,
            target_label=session.title,
            changes={"groups": [current, wanted]},
        )
    return {"preview": preview, "saved": True}


# ------------------------------------------------------------- one person's switch-offs


def person_sessions(enrollment: Enrollment) -> list[dict[str, Any]]:
    sessions = list(LiveSession.objects.filter(course_id=enrollment.course_id))
    groups = access.groups_of(s.pk for s in sessions)
    off = access.switched_off([enrollment.pk])[enrollment.pk]
    out = []
    for s in sessions:
        grouped = access.in_group(enrollment.program_id, groups[s.pk])
        out.append(
            {
                "id": s.pk,
                "title": s.title,
                "starts_at": s.starts_at,
                "ends_at": s.ends_at,
                "in_group": grouped,
                "switched_off": s.pk in off,
                "available": enrollment.state == Enrollment.State.ACTIVE
                and grouped
                and s.pk not in off,
            }
        )
    return out


def set_switched_off(request, enrollment_id: int, value: Any) -> Enrollment:
    """Exactly these sessions are off for this person (an empty list: all on)."""
    found = Enrollment.objects.filter(pk=enrollment_id).first()
    if found is None:
        raise LiveError("Not found.", 404)
    wanted = set(_ids(value, "Sessions"))
    with transaction.atomic():
        enrollment_locks.course(found.course_id)
        enrollment = enrollment_locks.enrollment(enrollment_id)
        on_course = set(
            LiveSession.objects.filter(course_id=enrollment.course_id).values_list("pk", flat=True)
        )
        if not wanted <= on_course:
            raise LiveError("One of those sessions isn’t on this course.")
        current = access.switched_off([enrollment.pk])[enrollment.pk]
        if wanted == current:
            return enrollment
        weeks.freeze([enrollment])
        SessionExclusion.objects.filter(
            enrollment=enrollment, session_id__in=current - wanted
        ).delete()
        SessionExclusion.objects.bulk_create(
            SessionExclusion(enrollment=enrollment, session_id=s, set_by=request.user)
            for s in sorted(wanted - current)
        )
        audit.record(
            request,
            "live.session_availability",
            target_type="enrollment",
            target_id=enrollment.pk,
            target_label=f"{enrollment.user.email} · {enrollment.course.slug}",
            changes={"switched_off": [sorted(current), sorted(wanted)]},
        )
    return enrollment


# ------------------------------------------------------------------------- materials


def _managed(request, session_id: int) -> LiveSession:
    """Lock the session and check, under the lock, that they still manage it."""
    try:
        session = locks.session(session_id)
    except LiveSession.DoesNotExist:
        raise LiveError("Not found.", 404) from None
    if not access.can_manage(request.user, session):
        raise LiveError("Not found.", 404)
    return session


def _next_order(session: LiveSession, when: str) -> int:
    top = session.materials.filter(when=when).aggregate(top=Max("order"))["top"]
    return 0 if top is None else top + 1


def _when(value: Any) -> str:
    if value not in SessionMaterial.When.values:
        raise LiveError("Say whether it is for before or after the session.")
    return str(value)


def _attachable(request, asset_id: Any) -> MediaAsset:
    if not isinstance(asset_id, int) or isinstance(asset_id, bool):
        raise LiveError("Choose a video.")
    asset = MediaAsset.objects.filter(pk=asset_id).first()
    if asset is None:
        raise LiveError("Not found.", 404)
    user = request.user
    mine = asset.uploaded_by_id == user.pk
    on_mine = any(
        access.can_manage(user, m.session)
        for m in SessionMaterial.objects.filter(media_asset=asset).select_related("session")
    )
    if not (mine or on_mine or access.is_admin(user)):
        raise LiveError("Not found.", 404)
    if asset.status != MediaAsset.Status.READY:
        raise LiveError("That video isn’t ready yet.")
    return asset


def first_copy_on(course_id: int, activity_id: Any) -> Activity:
    """The first copy of an activity of this course that a session can link to, or a 400."""
    from apps.progress import schedules

    if not isinstance(activity_id, int) or isinstance(activity_id, bool):
        raise LiveError("Choose a quiz or a mentor-rated activity.")
    if not Activity.objects.filter(pk=activity_id).exists():
        raise LiveError("Not found.", 404)
    root = Activity.objects.select_related("content_node__course_version").get(
        pk=schedules.roots([activity_id])[activity_id]
    )
    if root.content_node.course_version.course_id != course_id:
        raise LiveError("Choose a quiz or a mentor-rated activity from this session’s course.")
    if root.activity_type not in LINKABLE_TYPES:
        raise LiveError("Only a quiz or a mentor-rated activity can be linked here.")
    return root


def add_material(request, session_id: int, data: dict[str, Any]) -> SessionMaterial:
    kind = data.get("kind")
    with transaction.atomic():
        if kind == SessionMaterial.Kind.ACTIVITY:
            # The course before the session: the order Studio's delete takes them in.
            found = LiveSession.objects.filter(pk=session_id).values_list("course_id", flat=True)
            if found:
                enrollment_locks.course(found[0])
        session = _managed(request, session_id)
        when = _when(data.get("when"))
        title = clean_title(data.get("title"))
        if kind == SessionMaterial.Kind.LINK:
            url = clean_url(data.get("url"), required=True)
            material = SessionMaterial.objects.create(
                session=session,
                when=when,
                kind=kind,
                title=title,
                url=url,
                description=clean_description(data.get("description")),
                order=_next_order(session, when),
                added_by=request.user,
            )
        elif kind == SessionMaterial.Kind.VIDEO:
            if when != SessionMaterial.When.AFTER:
                raise LiveError("Recordings go under After.")
            asset = _attachable(request, data.get("media_asset"))
            material = SessionMaterial.objects.create(
                session=session,
                when=when,
                kind=kind,
                title=title,
                media_asset=asset,
                order=_next_order(session, when),
                added_by=request.user,
            )
        elif kind == SessionMaterial.Kind.ACTIVITY:
            if when != SessionMaterial.When.AFTER:
                raise LiveError("Quizzes and mentor-rated activities go under After.")
            activity = first_copy_on(session.course_id, data.get("activity"))
            if session.materials.filter(activity=activity).exists():
                raise LiveError("That is already under After.")
            material = SessionMaterial.objects.create(
                session=session,
                when=when,
                kind=kind,
                title=title,
                activity=activity,
                order=_next_order(session, when),
                added_by=request.user,
            )
        else:
            raise LiveError("Add a link, a recording, a quiz or a mentor-rated activity.")
        changes: dict[str, Any] = {
            "material": material.pk,
            "kind": kind,
            "when": when,
            "title": title,
        }
        if material.activity_id:
            changes["activity"] = material.activity_id
        audit.record(
            request,
            "live.material_added",
            target_type="live_session",
            target_id=session.pk,
            target_label=session.title,
            changes=changes,
        )
    return material


def _material(session: LiveSession, material_id: int) -> SessionMaterial:
    material = SessionMaterial.objects.filter(session=session, pk=material_id).first()
    if material is None:
        raise LiveError("Not found.", 404)
    return material


def update_material(
    request, session_id: int, material_id: int, data: dict[str, Any]
) -> SessionMaterial:
    with transaction.atomic():
        session = _managed(request, session_id)
        material = _material(session, material_id)
        before = {"title": material.title, "url": material.url, "description": material.description}
        if "title" in data:
            material.title = clean_title(data["title"])
        if "url" in data:
            if material.kind != SessionMaterial.Kind.LINK:
                raise LiveError("Only a link has a web address.")
            material.url = clean_url(data["url"], required=True)
        if "description" in data:
            if material.kind != SessionMaterial.Kind.LINK:
                raise LiveError("Only a link has a description.")
            material.description = clean_description(data["description"])
        material.save()
        after = {"title": material.title, "url": material.url, "description": material.description}
        if before != after:
            audit.record(
                request,
                "live.material_changed",
                target_type="live_session",
                target_id=session.pk,
                target_label=session.title,
                changes={k: [before[k], after[k]] for k in before if before[k] != after[k]},
            )
    return material


def remove_material(request, session_id: int, material_id: int) -> None:
    """The video itself is kept: only its place on this session goes."""
    with transaction.atomic():
        session = _managed(request, session_id)
        material = _material(session, material_id)
        material.delete()
        audit.record(
            request,
            "live.material_removed",
            target_type="live_session",
            target_id=session.pk,
            target_label=session.title,
            changes={"material": material_id, "title": material.title},
        )


def reorder(request, session_id: int, when: Any, value: Any) -> None:
    """The full order of one list (before or after): exactly the materials it holds now."""
    ids = _ids(value, "The order")
    with transaction.atomic():
        session = _managed(request, session_id)
        when = _when(when)
        current = set(session.materials.filter(when=when).values_list("pk", flat=True))
        if set(ids) != current:
            raise LiveError("The list changed meanwhile. Reload and try again.", 409)
        for position, pk in enumerate(ids):
            SessionMaterial.objects.filter(pk=pk).update(order=position)
        audit.record(
            request,
            "live.material_reordered",
            target_type="live_session",
            target_id=session.pk,
            target_label=session.title,
            changes={"when": when, "order": ids},
        )


def upload_recording(request, session_id: int, upload, title: Any) -> SessionMaterial:
    """Store the video and put it under After, in one transaction. If that transaction fails
    the stored file goes too, unless a committed row points at it."""
    stored = ""
    try:
        with transaction.atomic():
            session = _managed(request, session_id)
            name = clean_title(title) if isinstance(title, str) and title.strip() else "Recording"
            asset = media.create_asset(upload, request.user)
            stored = asset.original_path
            material = SessionMaterial.objects.create(
                session=session,
                when=SessionMaterial.When.AFTER,
                kind=SessionMaterial.Kind.VIDEO,
                title=name,
                media_asset=asset,
                order=_next_order(session, SessionMaterial.When.AFTER),
                added_by=request.user,
            )
            audit.record(
                request,
                "live.material_added",
                target_type="live_session",
                target_id=session.pk,
                target_label=session.title,
                changes={"material": material.pk, "kind": "video", "asset": asset.pk},
            )
    except BaseException:
        media.discard_unclaimed(stored)
        raise
    return material


def retry_recording(request, session_id: int, material_id: int) -> SessionMaterial:
    with transaction.atomic():
        session = _managed(request, session_id)
        material = _material(session, material_id)
        if material.media_asset is None:
            raise LiveError("Only a recording can be retried.")
        media.retry_asset(material.media_asset)
        audit.record(
            request,
            "live.recording_retried",
            target_type="live_session",
            target_id=session.pk,
            target_label=session.title,
            changes={"material": material.pk, "asset": material.media_asset_id},
        )
    material.media_asset.refresh_from_db()
    return material


# --------------------------------------------------------------- linking activities


def linkable(session: LiveSession) -> dict[str, Any]:
    """What a session can link to under After: the quizzes and mentor-rated activities of the
    course's newest published version, by module and lesson, each with what already decides
    when learners can take it (Studio times, a hide), since the link itself decides nothing."""
    from apps.progress import schedules
    from apps.progress.models import QuizVisibility

    version = (
        CourseVersion.objects.filter(
            course_id=session.course_id, state=CourseVersion.State.PUBLISHED
        )
        .order_by("-version")
        .first()
    )
    if version is None:
        return {"version": None, "activities": []}
    rows = list(
        Activity.objects.filter(
            content_node__course_version=version, activity_type__in=LINKABLE_TYPES
        ).select_related("content_node__parent__parent")
    )
    root_of = schedules.roots([a.pk for a in rows])
    configs = schedules.effective_configs(
        {a.pk: a.config for a in rows if a.activity_type == "mcq"}
    )
    hides = dict(
        QuizVisibility.objects.filter(quiz_id__in=set(root_of.values()))
        .exclude(mode=QuizVisibility.Mode.SHOWN)
        .values_list("quiz_id", "mode")
    )
    linked = set(session.materials.exclude(activity=None).values_list("activity_id", flat=True))

    def place(a: Activity):
        node = a.content_node
        lesson = node.parent if node.kind == ContentNode.Kind.SUBTOPIC else node
        module = lesson.parent if lesson is not None else None
        return (
            (
                module.order if module else 0,
                lesson.order if lesson else 0,
                node.order if node is not lesson else -1,
                a.order,
                a.pk,
            ),
            (module.title if module else ""),
            (lesson.title if lesson else ""),
        )

    from apps.activities import quiz

    out = []
    for a in sorted(rows, key=lambda a: place(a)[0]):
        _key, module_title, lesson_title = place(a)
        root = root_of[a.pk]
        timing = None
        if a.activity_type == "mcq" and quiz.is_scheduled(configs[a.pk]):
            plan = quiz.schedule(configs[a.pk])
            timing = {
                "opens_at": plan.opens_at.isoformat() if plan.opens_at else None,
                "closes_at": plan.closes_at.isoformat() if plan.closes_at else None,
            }
        out.append(
            {
                "id": root,
                "title": a.title,
                "type": a.activity_type,
                "module": module_title,
                "lesson": lesson_title,
                "timing": timing,
                "hidden": hides.get(root),
                "linked": root in linked,
            }
        )
    return {"version": version.version, "activities": out}


def remove_links_to(activity_ids, *, reason: str, by=None) -> int:
    """Studio is deleting these activities: remove the session links that name them, with one
    audit row each and a shared batch id. The caller holds the course lock (level COURSE); the
    sessions are locked here (LIVE_SESSION, in id order) in the same transaction, so a link
    being added at the same moment either lands first and is removed, or waits and is refused."""
    import uuid

    ids = set(activity_ids)
    if not ids:
        return 0
    found = list(
        SessionMaterial.objects.filter(activity_id__in=ids).values_list("pk", "session_id")
    )
    if not found:
        return 0
    sessions = locks.sessions(s for _, s in found)
    batch = uuid.uuid4().hex
    rows = list(SessionMaterial.objects.filter(activity_id__in=ids).order_by("session_id", "pk"))
    for m in rows:
        session = sessions[m.session_id]
        audit.record(
            None,
            "live.material_removed",
            actor=by,
            target_type="live_session",
            target_id=session.pk,
            target_label=session.title,
            changes={
                "material": m.pk,
                "title": m.title,
                "activity": m.activity_id,
                "reason": reason,
                "batch": batch,
            },
        )
    SessionMaterial.objects.filter(pk__in=[m.pk for m in rows]).delete()
    return len(rows)
