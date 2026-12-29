"""Moving a learner from the version they are on to the newest published one.

Nothing a learner did is ever deleted. What happens to each thing depends on whether it is the
*same* content in both versions. "Same" is decided by lineage, not by titles: each node and
activity remembers what it was cloned from (`origin`), so a renamed lesson is still the same
lesson.

* **Preserved**: the same activity with the same *fingerprint* (type, configuration, attempt
  limit, pass mark; `NOT_COMPARED` lists the settings that don't count). The learner's
  results on it (progress, attempts, watch credit, practice tickets, the mentor-rated case with
  every submission and rating) are **re-pointed** to the new version's activity. They are not
  copied, so reports never count them twice.
* **Changed**: the same activity but a different fingerprint (the quiz questions changed, the
  rubric changed). Old results are not comparable, so by default they **stay on the old
  version** as history and the learner does it afresh. A trainer can choose to carry specific
  ones over anyway (a typo fix); the preview says which fields changed.
* **Added**: new on the new version; starts empty.
* **Removed**: not on the new version. Whatever the learner did there stays attached to the old
  version, still visible in their history; it simply isn't counted toward the new one.
* **Lessons** marked complete are carried when the lesson exists in both, unless the move leaves
  something *more* to do there (a new required activity, or a changed one whose results stay
  behind): then the lesson is no longer complete (its tick stays on the old version as history,
  so nobody keeps a stale one). What was already unfinished when it was ticked (an admin marked
  the lesson complete, or a quiz failed with tries left) is no reason to take the tick away: it
  stays, `provisional`, as it was. One awaiting a mentor's rating stays awaiting.

* **Modules and lessons** switched off for this learner stay off on the new version (followed
  through lineage, so a renamed module is still the same module). One with no ancestor is
  **new**: on unless their group has it off, and the trainer may switch it off in the same step.
  What the learner did in anything switched off is moved like anything else (history kept) but
  isn't listed or counted in the preview, since it isn't part of their course.

Preview and apply are the same code. The preview runs it for real inside a transaction and rolls
it back, so what is shown is what will happen. Applying is one transaction with the learner's
rows locked, writes a `VersionMove`, and is refused while a practice ticket is open or being
scored (let it finish or close it first), or while an attempt at a scheduled quiz is open.
Moving someone who is already on the newest version is refused ("already up to date").
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps import lockorder
from apps.bot_sim.models import SimSession
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.manual_sim.models import QuizReview, SimCase
from apps.notifications import events
from apps.progress import schedules
from apps.progress import services as progress
from apps.progress.models import (
    ActivityAttempt,
    ActivityProgress,
    LessonCompletion,
    VideoWatch,
)

from . import locks, rules
from . import modules as modules_
from .errors import Conflict, EnrollmentError
from .models import Enrollment, GroupModuleSetting, VersionMove

# What kinds of work a learner can have on one activity, and the model that holds it.
WORK_MODELS: dict[str, Any] = {
    "progress": ActivityProgress,
    "attempts": ActivityAttempt,
    "watch": VideoWatch,
    "tickets": SimSession,
    "rated": SimCase,
    "quiz_reviews": QuizReview,
}


# ---------------------------------------------------------------------- fingerprints


# A quiz's exam settings: when it opens and closes, its time limit and exam mode. They say how the
# quiz is taken, not what a result means, and an admin can change the times for every version at
# once anyway (`progress.schedules`). So a copy that differs only in these is the same quiz, and
# moving a learner keeps their attempts, answers awaiting marks and marks with it.
EXAM_SETTINGS = ("opens_at", "closes_at", "time_limit_minutes", "exam_mode")

# Settings, by type, that don't change what a finished activity means: the exam settings above, how
# fast a video may be played and still count, and the reading time shown beside a reading.
NOT_COMPARED: dict[str, tuple[str, ...]] = {
    "mcq": EXAM_SETTINGS,
    "video": ("max_credited_rate",),
    "reading": ("estimated_read_minutes",),
}


def _limit_matters(activity: Activity) -> bool:
    """Is the attempt limit part of what a result means? Not for a quiz: it says how many tries
    there are, not what one is worth. The tries move with the learner and are counted against the
    new limit (`_settle_attempts`); leaving them behind would offer a quiz already taken."""
    return activity.activity_type != "mcq"


def _compared(activity: Activity) -> dict[str, Any]:
    config = activity.config if isinstance(activity.config, dict) else {}
    skip = NOT_COMPARED.get(activity.activity_type, ())
    return {k: v for k, v in config.items() if k not in skip}


def fingerprint(activity: Activity) -> str:
    """What has to match for an old result to still mean the same thing on the new copy."""
    return json.dumps(
        {
            "type": activity.activity_type,
            "config": _compared(activity),
            "attempts": activity.max_attempts if _limit_matters(activity) else None,
            "mastery": activity.mastery_threshold,
        },
        sort_keys=True,
        default=str,
    )


def changed_fields(old: Activity, new: Activity) -> list[str]:
    """Which parts differ, by name (shown to the trainer)."""
    out: list[str] = []
    if old.activity_type != new.activity_type:
        out.append("type")
    if old.max_attempts != new.max_attempts and _limit_matters(new):
        out.append("attempts")
    if old.mastery_threshold != new.mastery_threshold:
        out.append("pass mark")
    before, after = _compared(old), _compared(new)
    out += sorted(
        k
        for k in set(before) | set(after)
        if json.dumps(before.get(k), sort_keys=True, default=str)
        != json.dumps(after.get(k), sort_keys=True, default=str)
    )
    return out


# ------------------------------------------------------------------------ lineage


def _node_origins(course) -> dict[int, int | None]:
    nodes = ContentNode.objects.filter(course_version__course=course)
    return dict(nodes.values_list("id", "origin_id"))


def _activity_origins(course) -> dict[int, int | None]:
    activities = Activity.objects.filter(content_node__course_version__course=course)
    return dict(activities.values_list("id", "origin_id"))


def _ancestor(start: int, origins: dict[int, int | None], wanted: set[int]) -> int | None:
    """Follow `origin` links from `start` until one lands in `wanted` (the old version)."""
    seen = {start}
    current = origins.get(start)
    while current is not None and current not in seen:
        if current in wanted:
            return current
        seen.add(current)
        current = origins.get(current)
    return None


def target_for(enrollment: Enrollment) -> CourseVersion | None:
    return (
        CourseVersion.objects.filter(
            course=enrollment.course, state=CourseVersion.State.PUBLISHED, root_node__isnull=False
        )
        .order_by("-version")
        .first()
    )


def _open_exams(enrollment: Enrollment) -> list[str]:
    """Titles of the scheduled quizzes this learner has an attempt open at. (Any other quiz only
    notes that Start was pressed, which says nothing about whether they are still at it.)"""
    rows = ActivityProgress.objects.filter(
        user=enrollment.user,
        activity__content_node__course_version=enrollment.version,
        activity__activity_type="mcq",
        run_started_at__isnull=False,
    ).select_related("activity")
    return [r.activity.title for r in rows if schedules.is_scheduled(r.activity)]


def _exam_blocker(title: str) -> str:
    return (
        f"They have an attempt in progress at “{title}”. Let them finish it, or end it from the "
        "quiz’s results page, then move them."
    )


def blockers(enrollment: Enrollment, target: CourseVersion | None) -> list[str]:
    """Why this learner cannot be moved right now (empty = they can)."""
    out: list[str] = []
    if enrollment.state != Enrollment.State.ACTIVE:
        out.append("They are withdrawn from this course. Re-enroll them first.")
    if enrollment.course.archived_at is not None:
        out.append("The course is archived.")
    if target is None:
        out.append("The course has no published version.")
        return out
    if target.pk == enrollment.version_id:
        out.append("They are already on the newest version.")
    elif target.version < enrollment.version.version:
        out.append("The newest published version is older than the one they are on.")
    if SimSession.objects.filter(
        user=enrollment.user,
        preview=False,
        state__in=[SimSession.State.OPEN, SimSession.State.FINISHING],
        activity__content_node__course_version=enrollment.version,
    ).exists():
        out.append(
            "They have a practice ticket in progress. Let them finish it or close it, "
            "then move them."
        )
    out += [_exam_blocker(title) for title in _open_exams(enrollment)]
    return out


# --------------------------------------------------------------------------- engine


@dataclass
class _Item:
    target: Activity
    source: Activity | None
    status: str  # preserved | changed | added
    work: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    conflict: bool = False
    carried: bool = False


def _work_of(user, activity_ids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for kind, model in WORK_MODELS.items():
        qs = model.objects.filter(user=user, activity_id__in=activity_ids)
        # `order_by()` clears the model's default ordering, which would otherwise be part of the
        # DISTINCT and repeat an activity once per row.
        for activity_id in qs.order_by().values_list("activity_id", flat=True).distinct():
            out.setdefault(activity_id, []).append(kind)
    return {k: sorted(v) for k, v in out.items()}


def _execute(
    enrollment: Enrollment,
    target: CourseVersion,
    carry: set[int],
    new_off: set[int],
    *,
    by,
    now,
    record: bool,
) -> dict[str, Any]:
    """Do the move (inside the caller's transaction) and describe it. `new_off` are new modules
    of the target the trainer chose to switch off."""
    user, course, source = enrollment.user, enrollment.course, enrollment.version

    # Lock what a rating or a hand-in could be changing: cases first (the same order those use),
    # then the learner's progress rows.
    lockorder.take(lockorder.SIM_CASE)
    list(
        SimCase.objects.select_for_update(of=("self",)).filter(
            user=user, activity__content_node__course_version=source
        )
    )
    # Written quiz answers awaiting marks are locked the way a rating locks them: before the
    # learner's progress rows.
    lockorder.take(lockorder.QUIZ_REVIEW)
    list(
        QuizReview.objects.select_for_update(of=("self",)).filter(
            user=user, activity__content_node__course_version=source
        )
    )
    lockorder.take(lockorder.PROGRESS)
    list(
        ActivityProgress.objects.select_for_update(of=("self",)).filter(
            user=user, activity__content_node__course_version=source
        )
    )

    # Looked at again now the rows are locked: an attempt may have been started since `blockers`.
    for title in _open_exams(enrollment):
        raise Conflict(_exam_blocker(title))

    node_origin = _node_origins(course)
    act_origin = _activity_origins(course)
    src_node_ids = set(
        ContentNode.objects.filter(course_version=source).values_list("pk", flat=True)
    )
    src_acts = {a.pk: a for a in Activity.objects.filter(content_node__course_version=source)}

    tgt_nodes = list(ContentNode.objects.filter(course_version=target).order_by("order", "id"))
    tgt_by_id = {n.pk: n for n in tgt_nodes}
    tgt_acts = list(
        Activity.objects.filter(content_node__course_version=target).select_related("content_node")
    )
    src_nodes = {n.pk: n for n in ContentNode.objects.filter(course_version=source)}

    # Modules and lessons: off stays off (through lineage); one with no ancestor is new, and on
    # unless their group has it off or the trainer switched it off here.
    off_src = modules_.excluded_of(enrollment)
    tgt_modules = [n for n in tgt_nodes if n.kind == ContentNode.Kind.SEGMENT]
    module_ids = {n.pk for n in tgt_modules}
    part_status: dict[int, str] = {}
    for part in tgt_nodes:
        if part.kind not in rules.SWITCHABLE:
            continue
        ancestor = _ancestor(part.pk, node_origin, src_node_ids)
        part_status[part.pk] = "new" if ancestor is None else "off" if ancestor in off_src else "on"
    new_ids = {pk for pk, status in part_status.items() if status == "new"}
    if new_off - new_ids:
        raise EnrollmentError(
            "You can only switch off a module or lesson that is new in this version."
        )
    group_off = _off_for_group(enrollment, new_ids)
    off_target = {pk for pk, status in part_status.items() if status == "off"} | new_off | group_off
    if tgt_modules and module_ids <= off_target:
        raise Conflict(
            "Every module on the newest version is switched off for them (the ones they had "
            "were removed or are off). Give them a module first, then move them."
        )

    def hidden_in_target(node_id: int) -> bool:
        return _is_off(node_id, tgt_by_id, off_target)

    def hidden_in_source(node_id: int) -> bool:
        return _is_off(node_id, src_nodes, off_src)

    # Which old activity each new one continues (first one wins if lineage were ever ambiguous).
    taken: set[int] = set()
    pairs: dict[int, int] = {}
    for activity in sorted(tgt_acts, key=lambda a: (a.content_node_id, a.order, a.pk)):
        found = _ancestor(activity.pk, act_origin, set(src_acts))
        if found is not None and found not in taken:
            taken.add(found)
            pairs[activity.pk] = found

    work = _work_of(user, list(src_acts))
    items: list[_Item] = []
    for activity in tgt_acts:
        old_id = pairs.get(activity.pk)
        if old_id is None:
            items.append(_Item(activity, None, "added"))
            continue
        old = src_acts[old_id]
        same = fingerprint(old) == fingerprint(activity)
        item = _Item(
            activity,
            old,
            "preserved" if same else "changed",
            work=work.get(old_id, []),
            fields=[] if same else changed_fields(old, activity),
        )
        # The learner already has results on the new activity (they used both versions at some
        # point): moving would collide, so their earlier results stay where they are.
        item.conflict = bool(item.work) and any(
            model.objects.filter(user=user, activity=activity).exists()
            for model in WORK_MODELS.values()
        )
        items.append(item)

    carry_able = {i.target.pk for i in items if i.status == "changed" and i.work and not i.conflict}
    unknown = carry - carry_able
    if unknown:
        raise EnrollmentError(
            "Some of the items you chose can’t be carried over: they are unchanged, new, "
            "have nothing to carry, or already have results on the new version."
        )

    lesson_rows = {
        c.node_id: c for c in LessonCompletion.objects.filter(user=user, node_id__in=src_node_ids)
    }
    # For each ticked lesson, before anything moves: what it required, and what of that was still
    # to do although it was ticked.
    required_before = {
        pk: {a.pk for a in progress._required_activities(src_nodes[pk])} for pk in lesson_rows
    }
    undone_before = {pk: set(progress._unfinished(user, src_nodes[pk])[0]) for pk in lesson_rows}

    for item in items:
        if item.source is None or not item.work or item.conflict:
            continue
        if item.status == "preserved" or item.target.pk in carry:
            _repoint(user, item.source, item.target)
            item.carried = True

    # Lessons: carry the tick where the lesson exists in both, then judge it again.
    carried_from = {i.target.pk for i in items if i.carried}
    lesson_outcomes: dict[int, str] = {}
    left_lessons: list[dict[str, Any]] = []
    mapped_sources: set[int] = set()
    for node in tgt_nodes:
        if node.kind != ContentNode.Kind.TOPIC:
            continue
        old_id = _ancestor(node.pk, node_origin, src_node_ids)
        if old_id is None or old_id in mapped_sources:
            continue
        mapped_sources.add(old_id)
        row = lesson_rows.get(old_id)
        if row is None:
            continue
        if LessonCompletion.objects.filter(user=user, node=node).exists():
            lesson_outcomes[node.pk] = "left"  # already has its own completion on the new version
            continue
        # Judge the lesson with the results as they now stand on the new version. If the move left
        # more to do in it, it is no longer complete there, and its tick stays on the old version
        # as history. Otherwise the tick moves, provisional while anything is unfinished: what was
        # already undone when it was ticked, a quiz that only gained tries, or a rating awaited.
        pending, awaiting = progress._unfinished(user, node)
        more = [
            pk
            for pk in pending
            if pairs.get(pk) not in undone_before[old_id]
            and not (pk in carried_from and pairs.get(pk) in required_before[old_id])
        ]
        if more:
            lesson_outcomes[node.pk] = "reopened"
            continue
        LessonCompletion.objects.filter(pk=row.pk).update(
            node=node, provisional=bool(pending or awaiting)
        )
        lesson_outcomes[node.pk] = "open" if pending else "awaiting" if awaiting else "kept"
    for old_id in lesson_rows:
        if old_id not in mapped_sources:
            left_lessons.append({"id": old_id, "title": src_nodes[old_id].title})

    removed = [
        {
            "id": a.pk,
            "title": a.title,
            "type": a.activity_type,
            "lesson": _lesson_title(a, src_nodes),
            "work": work.get(a.pk, []),
            "has_work": bool(work.get(a.pk)),
        }
        for a in src_acts.values()
        if a.pk not in taken
    ]

    # What the trainer is shown leaves out what is switched off; the record below keeps it all.
    hidden_activity_ids = {a.pk for a in src_acts.values() if hidden_in_source(a.content_node_id)}
    result = _describe(
        source,
        target,
        [i for i in items if not hidden_in_target(i.target.content_node_id)],
        tgt_by_id,
        {pk: v for pk, v in lesson_outcomes.items() if not hidden_in_target(pk)},
        [r for r in removed if r["id"] not in hidden_activity_ids],
        [lesson for lesson in left_lessons if not hidden_in_source(lesson["id"])],
    )
    result["modules"] = [
        {
            "id": m.pk,
            "title": m.title,
            "status": part_status[m.pk],  # on | off | new
            "enabled": m.pk not in off_target,
            "group_off": m.pk in group_off,
            # The lessons there is something to say about: new here, or off for them.
            "lessons": [
                {
                    "id": n.pk,
                    "title": n.title,
                    "status": part_status[n.pk],
                    "enabled": n.pk not in off_target,
                    "group_off": n.pk in group_off,
                }
                for n in tgt_nodes
                if n.kind == ContentNode.Kind.TOPIC
                and n.parent_id == m.pk
                and part_status[n.pk] != "on"
            ],
        }
        for m in tgt_modules
    ]
    result["counts"]["modules_new"] = len(new_ids & module_ids)
    result["counts"]["modules_new_off"] = len(new_off & module_ids)
    if record:
        from apps.progress import weeks

        weeks.freeze([enrollment])  # weeks already open for them stay open
        enrollment.version = target
        enrollment.save(update_fields=["version"])
        modules_.write_choice(enrollment, off_target, by, lessons=True)
        VersionMove.objects.create(
            enrollment=enrollment,
            from_version=source,
            to_version=target,
            moved_by=by,
            moved_at=now,
            summary={
                "counts": result["counts"],
                "carried": [[i.source.pk, i.target.pk] for i in items if i.carried and i.source],
                "left_behind": [
                    i.source.pk for i in items if i.source is not None and i.work and not i.carried
                ]
                + [r["id"] for r in removed if r["has_work"]],
                "reopened": [pk for pk, v in lesson_outcomes.items() if v == "reopened"],
                "modules": {
                    "off": sorted(off_target & module_ids),
                    "new": sorted(new_ids & module_ids),
                    "new_off": sorted(new_off & module_ids),
                },
                "lessons_off": sorted(off_target - module_ids),
            },
        )
    return result


def _is_off(node_id: int, nodes: dict[int, ContentNode], off: set[int]) -> bool:
    """Is this node of one version switched off, or inside something that is?"""
    node = nodes.get(node_id)
    while node is not None:
        if node.pk in off:
            return True
        node = nodes.get(node.parent_id) if node.parent_id is not None else None
    return False


def _off_for_group(enrollment: Enrollment, node_ids: set[int]) -> set[int]:
    """Of these modules and lessons, those the learner's group has switched off."""
    if enrollment.program_id is None or not node_ids:
        return set()
    root_of = rules.roots(node_ids)
    off = set(
        GroupModuleSetting.objects.filter(
            program_id=enrollment.program_id,
            module_id__in=set(root_of.values()),
            available=False,
        ).values_list("module_id", flat=True)
    )
    return {pk for pk, root in root_of.items() if root in off}


def _lesson_title(activity: Activity, nodes: dict[int, ContentNode]) -> str:
    node = nodes.get(activity.content_node_id)
    if node is not None and node.kind == ContentNode.Kind.SUBTOPIC and node.parent_id in nodes:
        return nodes[node.parent_id].title
    return node.title if node else ""


def _repoint(user, old: Activity, new: Activity) -> None:
    """Move every row this learner has on `old` over to `new`."""
    for model in WORK_MODELS.values():
        model.objects.filter(user=user, activity=old).update(activity=new)
    if old.max_attempts != new.max_attempts and new.activity_type in ("mcq", "bot_sim"):
        _settle_attempts(user, new)


def _settle_attempts(user, activity: Activity) -> None:
    """After carrying results onto a different attempt limit, make the state honest: out of
    tries is "finished, not passed"; tries gained again is "started"."""
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    if row is None or row.state == ActivityProgress.State.COMPLETED:
        return
    if QuizReview.objects.filter(
        user=user, activity=activity, state=QuizReview.State.SUBMITTED
    ).exists():
        return  # waiting for marks: whether the tries are used up is decided when it is marked
    taken = ActivityAttempt.objects.filter(user=user, activity=activity).count()
    used_up = bool(activity.max_attempts) and taken >= activity.max_attempts
    wanted = ActivityProgress.State.EXHAUSTED if used_up else ActivityProgress.State.STARTED
    if row.state != wanted:
        row.state = wanted
        row.save(update_fields=["state"])


# ----------------------------------------------------------------------- the report


def _describe(source, target, items, tgt_by_id, lesson_outcomes, removed, left_lessons):
    def lesson_of(activity: Activity) -> ContentNode | None:
        node = tgt_by_id.get(activity.content_node_id)
        if node is None:
            return None
        if node.kind == ContentNode.Kind.SUBTOPIC:
            return tgt_by_id.get(node.parent_id)
        return node

    lessons: dict[int, dict[str, Any]] = {}
    for item in items:
        lesson = lesson_of(item.target)
        if lesson is None:
            continue
        entry = lessons.setdefault(
            lesson.pk,
            {
                "id": lesson.pk,
                "title": lesson.title,
                "module": tgt_by_id[lesson.parent_id].title
                if lesson.parent_id in tgt_by_id
                else "",
                "outcome": lesson_outcomes.get(lesson.pk),
                "activities": [],
            },
        )
        entry["activities"].append(
            {
                "id": item.target.pk,
                "title": item.target.title,
                "type": item.target.activity_type,
                "status": item.status,
                "work": item.work,
                "has_work": bool(item.work),
                "fields": item.fields,
                "conflict": item.conflict,
                "carried": item.carried,
                # A change can be carried over by choice (if there is anything to carry).
                "can_carry": item.status == "changed" and bool(item.work) and not item.conflict,
            }
        )
    for pk, outcome in lesson_outcomes.items():
        lessons.setdefault(
            pk,
            {
                "id": pk,
                "title": tgt_by_id[pk].title,
                "module": tgt_by_id[tgt_by_id[pk].parent_id].title
                if tgt_by_id[pk].parent_id in tgt_by_id
                else "",
                "outcome": outcome,
                "activities": [],
            },
        )["outcome"] = outcome

    counts = {
        "preserved": sum(1 for i in items if i.status == "preserved" and i.carried),
        "preserved_untouched": sum(1 for i in items if i.status == "preserved" and not i.work),
        "changed": sum(1 for i in items if i.status == "changed"),
        "changed_carried": sum(1 for i in items if i.status == "changed" and i.carried),
        "changed_with_work": sum(1 for i in items if i.status == "changed" and i.work),
        "added": sum(1 for i in items if i.status == "added"),
        "removed": len(removed),
        "removed_with_work": sum(1 for r in removed if r["has_work"]),
        "lessons_kept": sum(1 for v in lesson_outcomes.values() if v == "kept"),
        "lessons_awaiting": sum(1 for v in lesson_outcomes.values() if v == "awaiting"),
        "lessons_open": sum(1 for v in lesson_outcomes.values() if v == "open"),
        "lessons_reopened": sum(1 for v in lesson_outcomes.values() if v == "reopened"),
        "lessons_left": len(left_lessons) + sum(1 for v in lesson_outcomes.values() if v == "left"),
    }
    relevant = [
        e
        for e in lessons.values()
        if e["outcome"] or any(a["status"] != "preserved" or a["has_work"] for a in e["activities"])
    ]
    order = {n.pk: n.order for n in tgt_by_id.values()}
    relevant.sort(key=lambda e: (order.get(e["id"], 0), e["id"]))
    return {
        "from": {"id": source.pk, "number": source.version},
        "to": {"id": target.pk, "number": target.version},
        "counts": counts,
        "lessons": relevant,
        "removed": removed,
        "left_lessons": left_lessons,
    }


def losses(result: dict[str, Any]) -> dict[str, list[str]]:
    """From a preview: the titles of what the learner has done that doesn't come along. `redo`: a
    changed activity they start afresh; `removed`: no longer in the course; `lessons`: ticked, but
    there is more to do in them now."""
    lessons = result.get("lessons") or []
    return {
        "redo": [
            a["title"]
            for lesson in lessons
            for a in lesson["activities"]
            if a["status"] == "changed" and a["has_work"] and not a["carried"] and not a["conflict"]
        ],
        "removed": [r["title"] for r in result.get("removed") or [] if r["has_work"]],
        "lessons": [lesson["title"] for lesson in lessons if lesson["outcome"] == "reopened"],
    }


# ---------------------------------------------------------------------------- API


def preview(
    enrollment: Enrollment, carry: set[int] | None = None, new_off: set[int] | None = None
) -> dict[str, Any]:
    """What moving this learner would do, exactly: run for real, then roll back."""
    target = target_for(enrollment)
    problems = blockers(enrollment, target)
    base: dict[str, Any] = {"blockers": problems, "can_apply": not problems}
    if problems or target is None:
        return {
            **base,
            "from": {"id": enrollment.version_id, "number": enrollment.version.version},
            "to": {"id": target.pk, "number": target.version} if target else None,
        }
    try:
        with transaction.atomic():
            locks.course(enrollment.course_id)
            lockorder.take(lockorder.ENROLLMENT)
            locked = Enrollment.objects.select_for_update().get(pk=enrollment.pk)
            result = _execute(
                locked,
                target,
                set(carry or ()),
                set(new_off or ()),
                by=None,
                now=timezone.now(),
                record=False,
            )
            transaction.set_rollback(True)
    except Conflict as exc:  # something the trainer must fix first: shown, not an error page
        return {
            "blockers": [exc.message],
            "can_apply": False,
            "from": {"id": enrollment.version_id, "number": enrollment.version.version},
            "to": {"id": target.pk, "number": target.version},
        }
    return {**base, **result}


@transaction.atomic
def apply(
    enrollment: Enrollment,
    *,
    to_version_id: int | None,
    carry: set[int] | None = None,
    new_off: set[int] | None = None,
    by=None,
    now=None,
) -> dict[str, Any]:
    """Move the learner. `to_version_id` is the version the trainer was shown; if a newer one has
    been published since, nothing happens and they are asked to look again."""
    # The course first (the lock order), then the enrollment row only: locking the joined
    # user/course rows along with it would deadlock against a rating for the same learner.
    locks.course(enrollment.course_id)
    lockorder.take(lockorder.ENROLLMENT)
    # Locked on its own, then read with its joins (see `locks.enrollments`).
    list(Enrollment.objects.select_for_update().filter(pk=enrollment.pk).values("pk"))
    locked = Enrollment.objects.select_related("version", "course", "user").get(pk=enrollment.pk)
    target = target_for(locked)
    problems = blockers(locked, target)
    if problems:
        raise Conflict(problems[0])
    assert target is not None
    if to_version_id is not None and to_version_id != target.pk:
        raise Conflict("A newer version was published since you looked. Open the preview again.")
    result = _execute(
        locked,
        target,
        set(carry or ()),
        set(new_off or ()),
        by=by,
        now=now or timezone.now(),
        record=True,
    )
    # Only here, never in the preview (which runs `_execute` and rolls back): tell the learner.
    move = VersionMove.objects.filter(enrollment=locked).order_by("-id").first()
    if move is not None:
        events.moved(locked, move)
    return result
