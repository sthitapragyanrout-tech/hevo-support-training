"""One learner's scorecard: the points they have scored in the course and in Debug Lab, added up.

Nothing is scaled or weighted: a quiz worth 10 points counts 10, a Debug Lab incident worth 24
counts 24.

  Course     quizzes: the best try's points (one per choice question, `max_marks` per written one)
             practice tickets: the average score out of 5, per ticket
             mentor-rated work: the latest rating out of 5 (waived work left out)
  Debug Lab  the points Debug Lab counts for the intern (see `DebugLabResult.score_sum`), over
             the most those incidents could have scored

Only work that has a score yet counts on either side, so the percentage is "what they've scored
so far out of what that work was worth", and it doesn't drop as new work opens.

  total    = course points + Debug Lab points
  possible = what that course work + those Debug Lab incidents were worth
  percent  = total / possible × 100
"""

from __future__ import annotations

from typing import Any

PRACTICE_MAX = 5
RATED_MAX = 5


def _round(value: float) -> float:
    return round(value, 2)


def course_points(course: dict[str, Any]) -> dict[str, Any]:
    """Points scored in the course's own work, from the internal course summary."""
    earned = possible = 0.0
    items = 0
    for q in course.get("quizzes", []):
        worth = q.get("points") or 0
        if q.get("best") is None or not worth:
            continue
        earned += q["best"] * worth
        possible += worth
        items += 1
    for t in course.get("practice", []):
        if t.get("average") is None:
            continue
        earned += t["average"]
        possible += PRACTICE_MAX
        items += 1
    for r in course.get("rated", []):
        if r.get("status") == "waived" or r.get("last_score") is None:
            continue
        earned += r["last_score"]
        possible += RATED_MAX
        items += 1
    return {"earned": _round(earned), "possible": _round(possible), "items": items}


def debug_lab_points(results) -> dict[str, Any]:
    """Points from Debug Lab, over every source and part it has reported for this person."""
    earned = sum(r.score_sum for r in results)
    possible = sum(r.score_max for r in results)
    return {
        "earned": _round(earned),
        "possible": _round(possible),
        "incidents": sum(r.done for r in results),
    }


def combine(course: dict[str, Any], lab: dict[str, Any] | None) -> dict[str, Any]:
    lab = lab or {"earned": 0.0, "possible": 0.0, "incidents": 0}
    earned = _round(course["earned"] + lab["earned"])
    possible = _round(course["possible"] + lab["possible"])
    return {
        "course": course,
        "debug_lab": lab,
        "total": {
            "earned": earned,
            "possible": possible,
            "percent": round(100 * earned / possible, 1) if possible else None,
        },
    }


def scorecard(user, course: dict[str, Any]) -> dict[str, Any]:
    """The learner's scorecard for one course summary. Debug Lab's part is the same for every course
    (it's one programme), and empty until Debug Lab is connected."""
    from apps.activities.debug_lab import is_connected

    from .services import results_list

    lab = debug_lab_points(results_list(user)) if is_connected() else None
    return combine(course_points(course), lab)
