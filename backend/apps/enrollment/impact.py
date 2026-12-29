"""Changes to who gets which modules and lessons, shown before they are made.

Each change is asked for twice. Without a token the answer is a **preview**: who gains a module,
who loses one (with the work they did in it), who keeps their own setting, who keeps a module
until their open practice ticket ends; and a token. With that token the change is made, if
nothing in the preview has changed meanwhile; if something has, nothing is saved and the answer
is the new preview with a new token (`Stale`).

The token is a hash of the request, the rules and people it touches, and the preview rows
themselves (work figures included), worked out again under the course's and the enrollments'
locks when confirming. A learner's own work landing in the few milliseconds of the confirm isn't
blocked (learners don't take those locks), but no work is ever lost by a change of access.

Callers audit (they know the request). Group changes never write an intern's own settings.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.db.models import Q

from apps import lockorder
from apps.catalog.models import ContentNode, Course

from . import locks, rules
from .errors import Conflict, EnrollmentError
from .models import Enrollment, GroupModuleSetting, ModuleOverride, Program
from .modules import titles


class Stale(Conflict):
    """The preview the admin saw is out of date: nothing saved; here is the new one."""

    def __init__(self, preview: dict[str, Any]):
        super().__init__("Something changed since you looked. Check the new preview and confirm.")
        self.preview = preview


def token_of(inputs: Any, rows: Any) -> str:
    blob = json.dumps({"in": inputs, "rows": rows}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


# ----------------------------------------------------------------------------- shared


@dataclass(frozen=True)
class Part:
    """A module or a lesson of a course, as in the newest version that has it."""

    root: int  # its first copy, which every setting is kept under
    pk: int
    name: str
    module: Part | None = None  # a lesson's module; None for a module

    @property
    def title(self) -> str:
        """The name to show on its own: a lesson with its module's in front."""
        return f"{self.module.name} › {self.name}" if self.module else self.name


def course_tree(course: Course) -> list[tuple[Part, list[Part]]]:
    """Every module of the course with its lessons, in the newest version's order."""
    nodes = list(
        ContentNode.objects.filter(
            course_version__course=course, kind__in=rules.SWITCHABLE
        ).order_by("-course_version__version", "order", "id")
    )
    root_of = rules.roots(n.pk for n in nodes)
    newest: dict[int, ContentNode] = {}
    for n in nodes:
        newest.setdefault(root_of[n.pk], n)
    modules = {
        root: Part(root, n.pk, n.title)
        for root, n in newest.items()
        if n.kind == ContentNode.Kind.SEGMENT
    }
    lessons: dict[int, list[Part]] = defaultdict(list)
    for root, n in newest.items():
        if n.kind != ContentNode.Kind.TOPIC or n.parent_id is None:
            continue
        module = modules.get(root_of.get(n.parent_id, 0))
        if module is not None:
            lessons[module.root].append(Part(root, n.pk, n.title, module))
    return [(module, lessons[root]) for root, module in modules.items()]


def course_parts(course: Course) -> dict[int, Part]:
    """{first copy: the module or lesson}, each module followed by its lessons."""
    return {p.root: p for module, lessons in course_tree(course) for p in [module, *lessons]}


def to_roots(course: Course, ids: Any, what: str = "module") -> set[int]:
    """Module (or, with `what`, lesson) ids of any version of this course → their first copies.
    Refuses anything else. `what="part"` takes either."""
    noun = "module" if what == "part" else what
    if not isinstance(ids, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in ids
    ):
        raise EnrollmentError(f"Choose the {noun}s as a list of ids.")
    kinds = {
        "module": [ContentNode.Kind.SEGMENT],
        "lesson": [ContentNode.Kind.TOPIC],
        "part": list(rules.SWITCHABLE),
    }[what]
    known = set(
        ContentNode.objects.filter(
            pk__in=ids, course_version__course=course, kind__in=kinds
        ).values_list("pk", flat=True)
    )
    if set(ids) - known:
        raise EnrollmentError(f"One of the {noun}s isn’t part of this course.")
    return set(rules.roots(known).values())


def read_choices(course: Course, raw: Any, what: str = "module") -> dict[int, bool]:
    """`{id: "on" | "off"}` as sent → {first copy: on?}."""
    noun = "module" if what == "part" else what
    if not isinstance(raw, dict):
        raise EnrollmentError(f"Choose on or off for each {noun} you set.")
    out: dict[int, bool] = {}
    for key, value in raw.items():
        try:
            node_id = int(key)
        except (TypeError, ValueError) as exc:
            raise EnrollmentError(f"One of the {noun}s isn’t part of this course.") from exc
        if value not in ("on", "off"):
            raise EnrollmentError(f"Each {noun} is on or off.")
        (root,) = to_roots(course, [node_id], what)
        out[root] = value == "on"
    return out


def _outermost(nodes: set[int], module_of: dict[int, int]) -> set[int]:
    """These nodes without the lessons whose module is among them too: said once, not twice."""
    return {n for n in nodes if module_of.get(n) not in nodes}


def work_in(enrollments: list[Enrollment], lost: dict[int, set[int]]) -> dict[int, dict]:
    """What each intern did in the modules and lessons (version nodes) they would lose: lessons
    completed of the total, quiz attempts (written answers waiting for marks included), practice
    tickets finished and videos watched. A few queries whatever the number of people. A lesson
    isn't listed beside its own module (`_outermost`), so nothing is counted twice."""
    from apps.bot_sim.models import SimSession
    from apps.manual_sim.models import QuizReview
    from apps.progress.models import ActivityAttempt, ActivityProgress, LessonCompletion

    every = {m for ms in lost.values() for m in ms}
    out: dict[int, dict] = {}
    if not every:
        return out
    users = {e.user_id: e for e in enrollments if lost.get(e.pk)}
    inside = (
        Q(activity__content_node__in=every)
        | Q(activity__content_node__parent__in=every)
        | Q(activity__content_node__parent__parent__in=every)
    )

    lessons: dict[int, int] = defaultdict(int)
    for pk, parent_id in ContentNode.objects.filter(
        Q(parent_id__in=every) | Q(pk__in=every), kind=ContentNode.Kind.TOPIC
    ).values_list("pk", "parent_id"):
        for place in every.intersection((pk, parent_id)):
            lessons[place] += 1
    done: dict[tuple[int, int], int] = defaultdict(int)
    for user_id, node_id, module_id in LessonCompletion.objects.filter(
        Q(node__parent_id__in=every) | Q(node_id__in=every),
        user_id__in=users,
        provisional=False,
    ).values_list("user_id", "node_id", "node__parent_id"):
        for place in every.intersection((node_id, module_id)):
            done[(user_id, place)] += 1
    fields = (
        "user_id",
        "activity__content_node_id",
        "activity__content_node__parent_id",
        "activity__content_node__parent__parent_id",
    )
    counts: dict[str, dict[tuple[int, int], int]] = {
        k: defaultdict(int) for k in ("attempts", "tickets", "videos")
    }
    for kind_key, qs in (
        ("attempts", ActivityAttempt.objects.filter(activity__activity_type="mcq")),
        ("attempts", QuizReview.objects.filter(state=QuizReview.State.SUBMITTED)),
        (
            "tickets",
            SimSession.objects.filter(preview=False, state=SimSession.State.FINISHED),
        ),
        (
            "videos",
            ActivityProgress.objects.filter(
                activity__activity_type="video", state=ActivityProgress.State.COMPLETED
            ),
        ),
    ):
        for user_id, *places in (
            qs.filter(inside, user_id__in=users).values_list(*fields).iterator()
        ):
            for place in set(places) & every:
                counts[kind_key][(user_id, place)] += 1
    for user_id, e in users.items():
        mods = lost[e.pk]
        out[e.pk] = {
            "lessons_done": sum(done[(user_id, m)] for m in mods),
            "lessons_total": sum(lessons[m] for m in mods),
            "quiz_attempts": sum(counts["attempts"][(user_id, m)] for m in mods),
            "tickets_finished": sum(counts["tickets"][(user_id, m)] for m in mods),
            "videos_watched": sum(counts["videos"][(user_id, m)] for m in mods),
        }
    return out


def _person(e: Enrollment) -> dict[str, Any]:
    u = e.user
    return {
        "enrollment_id": e.pk,
        "name": (u.get_full_name() or u.get_username()).strip(),
        "email": u.email,
    }


def _diff(before, after) -> tuple[dict[int, set[int]], dict[int, set[int]], dict[int, set[int]]]:
    """Per enrollment: what is lost (on/held → off), gained (off → on/held), held after: as the
    learner has it, so a lesson counts only while its module is on, and one that goes or comes
    with its module isn't listed beside it."""
    module_of = rules.modules_of_lessons({n for now in after.values() for n in now})
    before = {eid: rules.effective(was, module_of) for eid, was in before.items()}
    after = {eid: rules.effective(now, module_of) for eid, now in after.items()}
    lost: dict[int, set[int]] = {}
    gained: dict[int, set[int]] = {}
    held: dict[int, set[int]] = {}
    for eid, now in after.items():
        was = before.get(eid, {})
        for out, found in (
            (lost, {m for m, s in now.items() if s == "off" and was.get(m) != "off"}),
            (gained, {m for m, s in now.items() if s != "off" and was.get(m) == "off"}),
            (held, {m for m, s in now.items() if s == "held" and was.get(m) != "held"}),
        ):
            out[eid] = _outermost(found, module_of)
    return lost, gained, held


def _ticket_titles(user_ids) -> dict[int, dict[int, str]]:
    """{user: {module and lesson: the activity of the ticket open in it}}."""
    from apps.bot_sim.models import SimSession

    out: dict[int, dict[int, str]] = defaultdict(dict)
    for user_id, title, *places in SimSession.objects.filter(
        user_id__in=set(user_ids),
        preview=False,
        state__in=[SimSession.State.OPEN, SimSession.State.FINISHING],
    ).values_list(
        "user_id",
        "activity__title",
        "activity__content_node_id",
        "activity__content_node__parent_id",
        "activity__content_node__parent__parent_id",
    ):
        for place in places:
            if place is not None:
                out[user_id][place] = title
    return out


def _rows(enrollments, before, after) -> dict[str, list[dict[str, Any]]]:
    lost, gained, held = _diff(before, after)
    work = work_in(enrollments, lost)
    tickets = _ticket_titles(e.user_id for e in enrollments if held.get(e.pk))
    out: dict[str, list[dict[str, Any]]] = {"losing": [], "gaining": [], "held": []}
    for e in sorted(enrollments, key=lambda r: r.pk):
        if lost.get(e.pk):
            out["losing"].append(
                {**_person(e), "modules": titles(lost[e.pk]), "work": work.get(e.pk)}
            )
        if gained.get(e.pk):
            out["gaining"].append({**_person(e), "modules": titles(gained[e.pk])})
        if held.get(e.pk):
            out["held"].append(
                {
                    **_person(e),
                    "modules": titles(held[e.pk]),
                    "tickets": sorted(tickets[e.user_id].get(m, "") for m in held[e.pk]),
                }
            )
    return out


def _decide(preview: dict[str, Any], token: Any) -> bool:
    """True: go ahead. None: just the preview. A token that doesn't match: `Stale`."""
    if token in (None, ""):
        return False
    if token != preview["impact_token"]:
        raise Stale(preview)
    return True


# ------------------------------------------------------------------- a group's setting


def group_settings(course: Course, program: Program) -> dict[int, bool]:
    return dict(
        GroupModuleSetting.objects.filter(
            program=program, module_id__in=set(course_parts(course))
        ).values_list("module_id", "available")
    )


def change_group_modules(
    course: Course, program: Program, off_ids: Any, token: Any, by, off_lessons: Any = None
) -> dict[str, Any]:
    """Set exactly which modules are off for everyone in `program` on `course`, and with
    `off_lessons` exactly which lessons (left out, the lessons' settings stay as they are).
    Interns' own settings are left as they are."""
    if program.archived_at is not None:
        raise Conflict("That group is archived.")
    off = to_roots(course, off_ids)
    lessons_off = None if off_lessons is None else to_roots(course, off_lessons, "lesson")
    known = course_parts(course)

    def wanted_now(current: dict[int, bool]) -> dict[int, bool]:
        """{first copy: on?} for everything, given what is stored."""
        return {
            r: current.get(r, True)
            if part.module is not None and lessons_off is None
            else r not in off and r not in (lessons_off or ())
            for r, part in known.items()
        }

    current = group_settings(course, program)
    # A group no longer linked to the course keeps its settings, but can't be given new ones.
    linked = program.items.filter(course=course).exists()
    wanted = wanted_now(current)
    changed = {r for r in known if current.get(r, True) != wanted[r]}
    if changed and not linked:
        raise EnrollmentError(
            f"{program.name} doesn’t include this course. Add the course to the group first."
        )
    with transaction.atomic():
        locks.course(course.pk)
        ids = list(
            Enrollment.objects.filter(
                course=course, program=program, state=Enrollment.State.ACTIVE
            ).values_list("pk", flat=True)
        )
        rows = locks.enrollments(ids)
        current = group_settings(course, program)  # again, under the lock
        wanted = wanted_now(current)
        changed = {r for r in known if current.get(r, True) != wanted[r]}
        before = rules.states(rows)
        after = rules.states(rows, settings_of={(program.pk, r): wanted[r] for r in known})
        preview_rows = _rows(rows, before, after)
        keep_own = _own_on(rows, changed)
        inputs = {
            "course": course.pk,
            "program": program.pk,
            "off": sorted(r for r in known if not wanted[r]),
            "settings": sorted(current.items()),
            "people": [(e.pk, e.state, e.program_id) for e in rows],
            "own": keep_own,
            "tickets": sorted(
                (u, sorted(m)) for u, m in rules.live_ticket_nodes(e.user_id for e in rows).items()
            ),
        }
        preview: dict[str, Any] = {
            **preview_rows,
            "keep_own_setting": len({eid for eid, _ in keep_own}),
            "changed_modules": titles(known[r].pk for r in changed),
            "impact_token": token_of(inputs, preview_rows),
        }
        if not _decide(preview, token):
            return {"preview": preview, "saved": False}
        from apps.progress import weeks

        weeks.freeze(rows)
        lockorder.take(lockorder.RULES)
        stored = {
            s.module_id: s
            for s in GroupModuleSetting.objects.select_for_update().filter(
                program=program, module_id__in=changed
            )
        }
        for r in sorted(changed):
            found = stored.get(r)
            if wanted[r]:
                if found is not None:
                    found.delete()  # on is the default: no row
            elif found is None:
                GroupModuleSetting.objects.create(
                    program=program, module_id=r, available=False, updated_by=by
                )
            else:
                found.available, found.updated_by = False, by
                found.save(update_fields=["available", "updated_by", "updated_at"])
        rules.refresh(rows)
    return {
        "preview": preview,
        "saved": True,
        "changes": {
            "group": program.name,
            "off_before": titles(known[r].pk for r in known if not current.get(r, True)),
            "off_after": titles(known[r].pk for r in known if not wanted[r]),
            "losing": len(preview["losing"]),
            "gaining": len(preview["gaining"]),
            "held": len(preview["held"]),
        },
    }


def _own_on(rows: list[Enrollment], modules: set[int]) -> list[tuple[int, int]]:
    """(enrollment, first copy) of the interns' own settings on these modules."""
    return sorted(
        ModuleOverride.objects.filter(enrollment__in=rows, module_id__in=modules).values_list(
            "enrollment_id", "module_id"
        )
    )


# ---------------------------------------------------------------- one intern's settings


def change_own(
    enrollment: Enrollment, wanted_raw: Any, token: Any, by, lessons_raw: Any = None
) -> dict[str, Any]:
    """Set exactly this intern's own settings: `{module id: "on" | "off"}`; a module left out
    follows their group (so leaving one out resets it). `lessons_raw` is the same for lessons;
    not given at all, their lesson settings stay as they are."""
    course = enrollment.course
    known = course_parts(course)
    wanted = read_choices(course, wanted_raw)
    if lessons_raw is not None:
        wanted.update(read_choices(course, lessons_raw, "lesson"))
    with transaction.atomic():
        locks.course(course.pk)
        (row,) = locks.enrollments([enrollment.pk])
        if row.state != Enrollment.State.ACTIVE:
            raise Conflict("They are withdrawn from this course; re-enroll them first.")
        if lessons_raw is None:
            wanted.update(
                (r, v)
                for r, v in row.module_overrides.values_list(  # type: ignore[attr-defined]
                    "module_id", "available"
                )
                if r in known and known[r].module is not None
            )
        plan = _plan_own(row, wanted, known)
        # "Always off" while they have a ticket open in that module: refused (no hold for this).
        if plan["blocked"]:
            raise Conflict(
                "They have a practice ticket in progress in something you are switching off. "
                "Let them finish it or close it first."
            )
        work = work_in([row], {row.pk: plan["lost"]}).get(row.pk)
        preview_rows = {"modules": plan["modules"], "work_lost": work}
        preview = {**preview_rows, "impact_token": token_of(plan["inputs"], preview_rows)}
        if not _decide(preview, token):
            return {"preview": preview, "saved": False}
        _apply_own([(row, wanted)], set(known), by)
    current = plan["current"]
    return {
        "preview": preview,
        "saved": True,
        "changes": {
            "before": {
                known[r].title: "on" if v else "off" for r, v in current.items() if r in known
            },
            "after": {known[r].title: "on" if v else "off" for r, v in wanted.items()},
        },
    }


def _plan_own(
    row: Enrollment,
    wanted: dict[int, bool],
    known: dict[int, Part],
    *,
    module_of: dict[int, int] | None = None,
    current: dict[int, bool] | None = None,
    group: dict[int, bool] | None = None,
    tickets: set[int] | None = None,
    before: dict[int, rules.State] | None = None,
    after: dict[int, rules.State] | None = None,
    root_of: dict[int, int] | None = None,
) -> dict[str, Any]:
    """What setting exactly these own settings (`wanted`: first copy → on?) would do to one
    locked, active enrollment: its modules and lessons before and after, the ones refused because
    a ticket is open there (`blocked`), the preview rows, what is lost and the token inputs. Saves
    nothing. The keyword arguments are what a caller already loaded for many people at once;
    left out, they are read here."""
    if current is None:
        current = dict(
            ModuleOverride.objects.filter(enrollment=row).values_list("module_id", "available")
        )
    if before is None:
        before = rules.states([row]).get(row.pk, {})
    if after is None:
        after = rules.states([row], overrides_of={row.pk: wanted}).get(row.pk, {})
    if tickets is None:
        tickets = rules.live_ticket_nodes([row.user_id]).get(row.user_id, set())
    if root_of is None:
        root_of = rules.roots(before)
    if module_of is None:
        module_of = rules.modules_of_lessons(after)
    newly_off = [
        m
        for m, s in after.items()
        if s == "off" and before.get(m) != "off" and wanted.get(root_of[m]) is False
    ]
    if group is None:
        group = (
            dict(
                GroupModuleSetting.objects.filter(
                    program_id=row.program_id, module_id__in=set(known)
                ).values_list("module_id", "available")
            )
            if row.program_id
            else {}
        )
    version_module = {root_of[m]: m for m in after}
    modules = []
    for r, node in known.items():
        m = version_module.get(r)
        if m is None:
            continue
        was, now = before[m], after[m]
        if was == now and current.get(r) == wanted.get(r):
            continue
        modules.append(
            {
                "id": m,
                "title": node.title,
                "group_says": "on" if group.get(r, True) else "off",
                "own_before": None if r not in current else ("on" if current[r] else "off"),
                "own_after": None if r not in wanted else ("on" if wanted[r] else "off"),
                "before": was,
                "after": now,
            }
        )
    return {
        "current": current,
        "before": before,
        "after": after,
        "version_module": version_module,
        "blocked": sorted(set(newly_off) & tickets),
        "modules": modules,
        "lost": _lost(before, after, module_of),
        "inputs": {
            "enrollment": row.pk,
            "wanted": sorted(wanted.items()),
            "own": sorted(current.items()),
            "group": row.program_id,
            "state": row.state,
            "group_settings": sorted(group.items()),
            "tickets": sorted(tickets),
        },
    }


def _lost(before, after, module_of) -> set[int]:
    was, now = rules.effective(before, module_of), rules.effective(after, module_of)
    return _outermost({m for m, s in now.items() if s == "off" and was.get(m) != "off"}, module_of)


def _apply_own(pairs: list[tuple[Enrollment, dict[int, bool]]], scope: set[int], by) -> None:
    """Write these own settings (each enrollment's settings on the modules in `scope` become
    exactly its `wanted`), with the weeks frozen first and the stored access refreshed after.
    The enrollments are locked by the caller."""
    from apps.progress import weeks

    from . import modules as modules_

    rows = [row for row, _ in pairs]
    weeks.freeze(rows)
    for row, wanted in pairs:
        modules_.write_overrides(row, {r: v for r, v in wanted.items() if r in scope}, scope, by)
    rules.refresh(rows)


# ------------------------------------------------------------ several interns at once


def _one_course(enrollment_ids: list[int]) -> Course:
    """The single course these enrollments are all on, or a refusal."""
    found = list(Enrollment.objects.filter(pk__in=enrollment_ids).values_list("pk", "course_id"))
    if len(found) != len(set(enrollment_ids)):
        raise EnrollmentError("Some of those enrollments don’t exist.", 404)
    courses = {c for _, c in found}
    if len(courses) != 1:
        raise EnrollmentError("Modules can be changed together only for one course.")
    return Course.objects.get(pk=courses.pop())


def _loaded(rows: list[Enrollment], known: dict[int, Part]) -> dict[str, Any]:
    """Everything the module rules read for these enrollments, in a few queries."""
    own: dict[int, dict[int, bool]] = defaultdict(dict)
    for eid, module_id, available in ModuleOverride.objects.filter(enrollment__in=rows).values_list(
        "enrollment_id", "module_id", "available"
    ):
        own[eid][module_id] = available
    settings: dict[int, dict[int, bool]] = defaultdict(dict)
    for program_id, module_id, available in GroupModuleSetting.objects.filter(
        program_id__in={r.program_id for r in rows if r.program_id}, module_id__in=set(known)
    ).values_list("program_id", "module_id", "available"):
        settings[program_id][module_id] = available
    tickets = rules.live_ticket_nodes({r.user_id for r in rows})
    before = rules.states(rows, tickets_of=tickets)
    root_of = rules.roots({m for states in before.values() for m in states})
    return {
        "own": own,
        "settings": settings,
        "tickets": tickets,
        "before": before,
        "root_of": root_of,
        "module_of": rules.modules_of_lessons(root_of),
    }


def bulk_module_states(enrollment_ids: list[int]) -> dict[str, Any]:
    """For the bulk dialog: per module of the course (its lessons inside it), how the selected
    people stand: on, off, held by a ticket, or not in their version; their own settings; what
    their groups say. A lesson's figures are its own setting, whatever its module's is."""
    course = _one_course(enrollment_ids)
    tree = course_tree(course)
    known = {p.root: p for module, lessons in tree for p in [module, *lessons]}
    rows = list(
        Enrollment.objects.select_related("program", "version").filter(pk__in=enrollment_ids)
    )
    active = [r for r in rows if r.state == Enrollment.State.ACTIVE]
    data = _loaded(active, known)
    present_of = {
        r.pk: {data["root_of"][m]: m for m in data["before"].get(r.pk, {})} for r in active
    }

    def standing(root: int) -> dict[str, Any]:
        counts = {"on": 0, "off": 0, "held": 0, "missing": 0, "own_on": 0, "own_off": 0}
        missing_in: dict[int, int] = defaultdict(int)
        group_off: dict[str, int] = defaultdict(int)
        for r in active:
            m = present_of[r.pk].get(root)
            if m is None:
                counts["missing"] += 1
                missing_in[r.version.version] += 1
                continue
            counts[data["before"][r.pk][m]] += 1
            own = data["own"][r.pk].get(root)
            if own is not None:
                counts["own_on" if own else "own_off"] += 1
            elif r.program_id and data["settings"][r.program_id].get(root) is False:
                group_off[r.program.name] += 1  # type: ignore[union-attr]
        present_n = len(active) - counts["missing"]
        if present_n == 0:
            status = "missing"
        elif counts["off"] == 0:
            status = "enabled"
        elif counts["off"] == present_n:
            status = "disabled"
        else:
            status = "mixed"
        return {
            "id": known[root].pk,
            "title": known[root].name,
            "status": status,
            **counts,
            "missing_in": [{"version": v, "people": n} for v, n in sorted(missing_in.items())],
            "group_off": [{"group": g, "people": n} for g, n in sorted(group_off.items())],
        }

    return {
        "course": {"id": course.pk, "title": course.title},
        "people": len(active),
        "withdrawn": len(rows) - len(active),
        "modules": [
            {**standing(module.root), "lessons": [standing(p.root) for p in lessons]}
            for module, lessons in tree
        ],
    }


def change_own_bulk(enrollment_ids: list[int], changes_raw: Any, token: Any, by) -> dict[str, Any]:
    """Enable ("on": Always on) or disable ("off": Always off) these modules and lessons for every
    one of these people, all or nothing: `{module or lesson id: "on" | "off"}`. Each person's
    other own settings, and every group setting, stay exactly as they are. Without a token: the
    preview. Each person goes through the one-person rules (`_plan_own`, `_apply_own`)."""
    if not isinstance(changes_raw, dict) or not changes_raw:
        raise EnrollmentError("Choose at least one module to change.")
    course = _one_course(enrollment_ids)
    known = course_parts(course)
    changes = read_choices(course, changes_raw, "part")
    with transaction.atomic():
        locks.course(course.pk)
        rows = locks.enrollments(enrollment_ids)
        gone = [r for r in rows if r.state != Enrollment.State.ACTIVE]
        if gone:
            names = ", ".join(_person(r)["name"] for r in gone)
            raise Conflict(
                f"Nothing was changed: {names} {'is' if len(gone) == 1 else 'are'} withdrawn."
            )
        data = _loaded(rows, known)
        presence = {
            r.pk: {data["root_of"][m]: m for m in data["before"].get(r.pk, {})} for r in rows
        }
        for root in changes:
            lacking = [r for r in rows if root not in presence[r.pk]]
            if lacking:
                versions = sorted({r.version.version for r in lacking})
                raise EnrollmentError(
                    f"{known[root].title} isn’t in version "
                    f"{', '.join(str(v) for v in versions)} for {len(lacking)} of them, "
                    "so it can’t be changed for everyone."
                )
        wanted_of = {r.pk: {**data["own"][r.pk], **changes} for r in rows}
        after_all = rules.states(rows, overrides_of=wanted_of, tickets_of=data["tickets"])
        plans = {
            r.pk: _plan_own(
                r,
                wanted_of[r.pk],
                known,
                current=dict(data["own"][r.pk]),
                group=dict(data["settings"].get(r.program_id, {})) if r.program_id else {},
                tickets=data["tickets"].get(r.user_id, set()),
                before=data["before"][r.pk],
                after=after_all[r.pk],
                root_of=data["root_of"],
                module_of=data["module_of"],
            )
            for r in rows
        }
        blocked = [
            {
                **_person(r),
                "modules": titles(plans[r.pk]["blocked"]),
            }
            for r in rows
            if plans[r.pk]["blocked"]
        ]
        had = {r.pk: rules.effective(data["before"][r.pk], data["module_of"]) for r in rows}
        gets = {r.pk: rules.effective(after_all[r.pk], data["module_of"]) for r in rows}
        summary = []
        for root, on in changes.items():
            entry: dict[str, Any] = {"id": known[root].pk, "title": known[root].title}
            was = {r.pk: had[r.pk][presence[r.pk][root]] for r in rows}
            now = {r.pk: gets[r.pk][presence[r.pk][root]] for r in rows}
            own_was = {r.pk: data["own"][r.pk].get(root) for r in rows}
            if on:
                entry.update(
                    action="on",
                    gaining=sum(1 for r in rows if was[r.pk] == "off" and now[r.pk] != "off"),
                    already=sum(1 for r in rows if was[r.pk] != "off" and now[r.pk] != "off"),
                    # A lesson switched on in a module that is off: they still won't see it.
                    module_off=sum(1 for r in rows if now[r.pk] == "off"),
                    held=sum(1 for r in rows if was[r.pk] == "held"),
                    replacing_own=sum(1 for r in rows if own_was[r.pk] is False),
                    keeping_own=sum(1 for r in rows if own_was[r.pk] is True),
                )
            else:
                losing = [r for r in rows if was[r.pk] != "off"]
                # What was done in a lesson that goes with its module is listed there.
                module = known[root].module
                inside = module is not None and changes.get(module.root) is False
                work = (
                    {}
                    if inside
                    else work_in(losing, {r.pk: {presence[r.pk][root]} for r in losing})
                )
                entry.update(
                    action="off",
                    losing=len(losing),
                    already=len(rows) - len(losing),
                    held=sum(1 for r in rows if was[r.pk] == "held"),
                    replacing_own=sum(1 for r in rows if own_was[r.pk] is True),
                    keeping_own=sum(1 for r in rows if own_was[r.pk] is False),
                    with_work=[
                        {**_person(r), "work": work[r.pk]}
                        for r in losing
                        if r.pk in work
                        and any(v for k, v in work[r.pk].items() if k != "lessons_total")
                    ],
                )
            summary.append(entry)
        people = [
            {**_person(r), "modules": plans[r.pk]["modules"]}
            for r in rows
            if plans[r.pk]["modules"]
        ]
        preview_rows = {"modules": summary, "people": people, "blocked": blocked}
        inputs = {
            "operation": "bulk_modules",
            "actor": getattr(by, "pk", None),
            "course": course.pk,
            "enrollments": sorted(r.pk for r in rows),
            "changes": sorted(changes.items()),
            "rows": [
                {
                    **plans[r.pk]["inputs"],
                    "version": r.version_id,
                    "present": sorted(presence[r.pk]),
                }
                for r in rows
            ],
        }
        preview = {**preview_rows, "impact_token": token_of(inputs, preview_rows)}
        if not _decide(preview, token):
            return {"preview": preview, "saved": False}
        if blocked:
            raise Conflict(
                "Nothing was changed: "
                + "; ".join(
                    f"{b['name']} has a practice ticket open in {', '.join(b['modules'])}"
                    for b in blocked
                )
                + ". Let them finish or close those tickets first."
            )
        touched = [
            r
            for r in rows
            if any(data["own"][r.pk].get(root) != on for root, on in changes.items())
        ]
        _apply_own([(r, wanted_of[r.pk]) for r in touched], set(changes), by)

    def say(value: bool | None) -> str:
        return "follows group" if value is None else ("on" if value else "off")

    return {
        "preview": preview,
        "saved": True,
        "audit": [
            (
                r,
                {
                    "before": {known[x].title: say(data["own"][r.pk].get(x)) for x in changes},
                    "after": {known[x].title: say(v) for x, v in changes.items()},
                },
            )
            for r in touched
        ],
    }


# ---------------------------------------------------------------- an intern's group


def change_group(enrollment: Enrollment, program: Program | None, token: Any) -> dict[str, Any]:
    """Move an intern to another group (or none). Their own settings go with them unchanged."""
    from . import sessions_hook

    course = enrollment.course
    if program is not None:
        if program.archived_at is not None:
            raise Conflict("That group is archived.")
        if not program.items.filter(course=course).exists():
            raise EnrollmentError(
                f"{program.name} doesn’t include this course. Add the course to the group first."
            )
    with transaction.atomic():
        locks.course(course.pk)
        (row,) = locks.enrollments([enrollment.pk])
        target = program.pk if program is not None else None
        before = rules.states([row])
        after = rules.states([row], program_of={row.pk: target})
        preview_rows = _rows([row], before, after)
        known = course_parts(course)
        own = dict(
            ModuleOverride.objects.filter(enrollment=row).values_list("module_id", "available")
        )
        new_group = (
            dict(
                GroupModuleSetting.objects.filter(
                    program_id=target, module_id__in=set(known)
                ).values_list("module_id", "available")
            )
            if target
            else {}
        )
        old_group = (
            dict(
                GroupModuleSetting.objects.filter(
                    program_id=row.program_id, module_id__in=set(known)
                ).values_list("module_id", "available")
            )
            if row.program_id
            else {}
        )
        kept = [
            {
                "title": known[r].title,
                "own": "on" if v else "off",
                "matches_new_group": v == new_group.get(r, True),
            }
            for r, v in sorted(own.items())
            if r in known
        ]
        sessions = sessions_hook.group_change(row, target)
        preview_rows = {**preview_rows, "own_settings": kept, "sessions": sessions["rows"]}
        inputs = {
            "enrollment": row.pk,
            "from": row.program_id,
            "to": target,
            "state": row.state,
            "old_group": sorted(old_group.items()),
            "new_group": sorted(new_group.items()),
            "own": sorted(own.items()),
            "sessions": sessions["inputs"],
            "tickets": sorted(rules.live_ticket_nodes([row.user_id]).get(row.user_id, set())),
        }
        preview = {
            **preview_rows,
            "from": row.program.name if row.program else None,
            "to": program.name if program else None,
            "impact_token": token_of(inputs, preview_rows),
        }
        if not _decide(preview, token):
            return {"preview": preview, "saved": False}
        from apps.progress import weeks

        weeks.freeze([row])
        before_name = row.program.name if row.program else None
        row.program = program
        row.save(update_fields=["program"])
        rules.refresh([row])
    return {
        "preview": preview,
        "saved": True,
        "changes": {
            "from": before_name or "no group",
            "to": program.name if program else "no group",
        },
    }


# ------------------------------------------------------------------- members of a group


def group_members(program: Program) -> list[dict[str, Any]]:
    """Everyone with an active enrollment counting under `program`, and what those are."""
    rows = (
        Enrollment.objects.filter(program=program, state=Enrollment.State.ACTIVE)
        .select_related("user", "course", "version__root_node")
        .order_by("user__email", "course__id")
    )
    people: dict[int, dict[str, Any]] = {}
    for e in rows:
        who = people.setdefault(
            e.user_id,
            {
                "id": e.user_id,
                "name": e.user.get_full_name() or e.user.email,
                "email": e.user.email,
                "courses": [],
            },
        )
        who["courses"].append(
            {
                "enrollment_id": e.pk,
                "title": e.version.root_node.title if e.version.root_node else e.course.slug,
            }
        )
    return list(people.values())


def remove_members(program: Program, user_ids: list[int], *, withdraw: bool, by) -> dict[str, int]:
    """Take people out of a group, all or nothing. By default their enrollments stay (they just
    stop counting under the group, so its module settings stop applying to them). With
    `withdraw`, their enrollments counting under the group are withdrawn as well."""
    from . import services

    with transaction.atomic():
        wanted = list(
            Enrollment.objects.filter(program=program, user_id__in=user_ids)
            .order_by("pk")
            .values_list("pk", "course_id", "state")
        )
        if not wanted:
            raise EnrollmentError("None of those people are in this group.")
        locks.courses(sorted({c for _, c, _ in wanted}))
        rows = locks.enrollments([pk for pk, _, _ in wanted])
        out = {"people": len({r.user_id for r in rows}), "enrollments": 0, "withdrawn": 0}
        for row in rows:
            if row.state == Enrollment.State.ACTIVE:
                if withdraw:
                    services.withdraw(row, f"Removed from {program.name}", by=by)
                    out["withdrawn"] += 1
                    Enrollment.objects.filter(pk=row.pk).update(program=None)
                else:
                    first = change_group(row, None, None)
                    change_group(row, None, first["preview"]["impact_token"])
            else:
                Enrollment.objects.filter(pk=row.pk).update(program=None)
            out["enrollments"] += 1
    return out


def delete_program(program: Program) -> None:
    """Delete a group that has no one in it. Its course list and module settings go with it;
    withdrawn enrollments that still carry its name just lose the label."""
    from apps.live.models import SessionGroup

    with transaction.atomic():
        tagged = list(
            Enrollment.objects.filter(program=program).values_list("pk", "course_id", "state")
        )
        locks.courses(sorted({c for _, c, _ in tagged}))
        rows = locks.enrollments([pk for pk, _, _ in tagged])
        members = len({r.user_id for r in rows if r.state == Enrollment.State.ACTIVE})
        if members:
            raise Conflict(
                f"{program.name} still has {members} "
                f"{'person' if members == 1 else 'people'}. Remove them first."
            )
        if SessionGroup.objects.filter(program=program).exists():
            raise Conflict(
                f"{program.name} is used by live sessions. Take it off those sessions first."
            )
        GroupModuleSetting.objects.filter(program=program).delete()
        program.delete()
