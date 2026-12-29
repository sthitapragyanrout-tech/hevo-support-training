"""
The quiz (`mcq`) activity: what a learner may see, how answers are judged, and
what is revealed afterwards. Pure functions over the activity's `config` — no
Django, no database — so every rule here is unit-testable and the answer key
has exactly one door out of the server (`reveal`).

A question is `{text, choices: [str], answer: int | [int], explanation?: str}`.
`answer` as a list means "select all that apply". Questions are addressed by
position: a published version never changes, so positions are stable.

A **written** question is `{type: "written", text, max_marks (1–10), reference_answer, key_points?,
explanation?}`: the learner types an answer and a mentor or trainer gives it marks from 0 to
`max_marks`, with up to two decimal places (2.5 is fine). A choice question is worth one point
(all-or-nothing); a written one is worth its `max_marks`. A quiz with no written question behaves
exactly as it always has.

**Part marks** (`part_marks: true` on the quiz, off unless set): a multiple-answer question is worth
one mark per correct option. Picking only correct options earns one mark for each; picking any
wrong option earns 0. Single-answer questions stay at 1 mark. Such a question's stored result is
`{kind: "choice", marks, max}` instead of a bool (see `choice_detail`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

DEFAULT_PASS_THRESHOLD = 0.7
WRITTEN = "written"
PART_MARKS = "part_marks"
MAX_MARKS = 10
# Marks a person gives may have up to this many decimal places (2.5, 1.25).
MARK_PLACES = 2
# One written answer, and the whole set of written answers in an attempt.
MAX_WRITTEN_CHARS = 4000
MAX_WRITTEN_TOTAL_CHARS = 20000


class InvalidAnswers(ValueError):
    """The submission isn't a complete, well-formed set of answers."""


@dataclass(frozen=True)
class ScoreResult:
    score: float  # 0–1: points earned / points on offer
    correct: int  # points earned (correct questions, when each is worth 1)
    total: int  # points on offer
    passed: bool
    needed: int  # points needed to pass
    results: list[bool | dict[str, Any]]  # per question, in order (see `choice_detail`)


def questions(config: Any) -> list[dict[str, Any]]:
    raw = config.get("questions") if isinstance(config, dict) else None
    return [q for q in raw if isinstance(q, dict)] if isinstance(raw, list) else []


def pass_threshold(config: Any) -> float:
    value = config.get("pass_threshold") if isinstance(config, dict) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return DEFAULT_PASS_THRESHOLD
    return float(value)


# ---------------------------------------------------------------- schedule

MAX_TIME_LIMIT_MINUTES = 600


@dataclass(frozen=True)
class Schedule:
    """When a quiz may be started and how long an attempt lasts. Every part is optional; a quiz
    with any of them is "scheduled": its questions are handed out only when an attempt starts
    (see `progress.runs`), and each attempt has a server-held deadline."""

    opens_at: datetime | None = None
    closes_at: datetime | None = None
    time_limit: timedelta | None = None

    @property
    def any(self) -> bool:
        return bool(self.opens_at or self.closes_at or self.time_limit)

    def payload(self) -> dict[str, Any]:
        return {
            "opens_at": self.opens_at.isoformat() if self.opens_at else None,
            "closes_at": self.closes_at.isoformat() if self.closes_at else None,
            "time_limit_minutes": int(self.time_limit.total_seconds() // 60)
            if self.time_limit
            else None,
        }


def _moment(value: Any) -> datetime | None:
    """An ISO date-time with a time zone, or None (absent, empty, unreadable or zone-less)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _minutes(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= MAX_TIME_LIMIT_MINUTES else None


def schedule(config: Any) -> Schedule:
    if not isinstance(config, dict):
        return Schedule()
    minutes = _minutes(config.get("time_limit_minutes"))
    return Schedule(
        opens_at=_moment(config.get("opens_at")),
        closes_at=_moment(config.get("closes_at")),
        time_limit=timedelta(minutes=minutes) if minutes else None,
    )


def is_scheduled(config: Any) -> bool:
    return schedule(config).any


def schedule_problems(config: Any) -> list[str]:
    if not isinstance(config, dict):
        return []
    problems: list[str] = []
    for key, label in (("opens_at", "Opens at"), ("closes_at", "Closes at")):
        raw = config.get(key)
        if raw not in (None, "") and _moment(raw) is None:
            problems.append(f"{label} must be a date and time with a time zone.")
    raw_limit = config.get("time_limit_minutes")
    if raw_limit is not None and _minutes(raw_limit) is None:
        problems.append(
            f"The time limit must be a whole number of minutes from 1 to {MAX_TIME_LIMIT_MINUTES}."
        )
    plan = schedule(config)
    if plan.opens_at and plan.closes_at and plan.closes_at <= plan.opens_at:
        problems.append("The closing time must be after the opening time.")
    return problems


def partial_answers(config: Any, raw: Any) -> list[Any]:
    """A timed attempt's answers as far as they go: what is valid is kept, anything missing or
    malformed counts as unanswered (an empty choice list, or empty text). Used when time runs out
    or for a scheduled submit, where "answer every question" can't be required."""
    given = raw if isinstance(raw, list) else []
    out: list[Any] = []
    written_chars = 0
    for index, question in enumerate(questions(config)):
        picked = given[index] if index < len(given) else None
        if is_written(question):
            text = picked.strip()[:MAX_WRITTEN_CHARS] if isinstance(picked, str) else ""
            text = text[: max(0, MAX_WRITTEN_TOTAL_CHARS - written_chars)]
            written_chars += len(text)
            out.append(text)
            continue
        count = len(_choices(question))
        if not isinstance(picked, list) or not all(
            isinstance(p, int) and not isinstance(p, bool) and 0 <= p < count for p in picked
        ):
            out.append([])
            continue
        unique = sorted(set(picked))
        out.append(unique if is_multiple(question) or len(unique) == 1 else [])
    return out


def exam_mode(config: Any) -> bool:
    """Exam mode: copy and paste are turned off for the learner (they are told so), and how often
    they leave the quiz is recorded for admins (they are not told; see `progress.services`)."""
    return isinstance(config, dict) and config.get("exam_mode") is True


def is_multiple(question: dict[str, Any]) -> bool:
    return isinstance(question.get("answer"), list)


def correct_choices(question: dict[str, Any]) -> list[int]:
    answer = question.get("answer")
    raw = answer if isinstance(answer, list) else [answer]
    return sorted({a for a in raw if isinstance(a, int) and not isinstance(a, bool)})


def is_written(question: dict[str, Any]) -> bool:
    return question.get("type") == WRITTEN


def has_written(config: Any) -> bool:
    return any(is_written(q) for q in questions(config))


def part_marks(config: Any) -> bool:
    """Do multiple-answer questions earn part marks (one per correct option)? Off unless set."""
    return isinstance(config, dict) and config.get(PART_MARKS) is True


def _marks_each_option(question: dict[str, Any], config: Any) -> bool:
    return part_marks(config) and is_multiple(question) and not is_written(question)


def choice_worth(question: dict[str, Any], config: Any) -> int:
    """What a choice question is worth: 1, or with part marks on, one per correct option of a
    multiple-answer question."""
    if _marks_each_option(question, config):
        return max(len(correct_choices(question)), 1)
    return 1


def choice_detail(question: dict[str, Any], picked: Any, config: Any) -> bool | dict[str, Any]:
    """The stored result of one choice question. All-or-nothing (the picked set must equal the
    correct set) is a bool, as it always was. With part marks on, a multiple-answer question is
    `{kind: "choice", marks, max}`: one mark per correct option picked, and 0 if any wrong option
    is picked (or nothing is)."""
    chosen = [p for p in picked if isinstance(p, int)] if isinstance(picked, list) else []
    correct = correct_choices(question)
    if not _marks_each_option(question, config):
        return sorted(set(chosen)) == correct
    picked_set = set(chosen)
    right = picked_set <= set(correct) and bool(picked_set)
    return {
        "kind": "choice",
        "marks": len(picked_set) if right else 0,
        "max": choice_worth(question, config),
    }


def detail_marks(detail: Any) -> tuple[float, int]:
    """(earned, possible) for one stored choice result: a bool is 1 or 0 out of 1."""
    if isinstance(detail, dict):
        return float(detail.get("marks") or 0), int(detail.get("max") or 0)
    return float(bool(detail)), 1


def detail_correct(detail: Any) -> bool:
    """Was a stored choice result fully right (every mark earned)?"""
    earned, possible = detail_marks(detail)
    return possible > 0 and earned >= possible


def stored_choice(detail: Any) -> bool | dict[str, Any]:
    """A choice result as it goes onto an attempt: a part-marks result as it is, else a bool."""
    if isinstance(detail, dict):
        return {"kind": "choice", "marks": detail.get("marks") or 0, "max": detail.get("max") or 0}
    return bool(detail)


def max_marks(question: dict[str, Any]) -> int:
    """What a written question is worth (a whole number, 1–10; 1 if it is missing or odd)."""
    value = question.get("max_marks")
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_MARKS:
        return 1
    return value


def total_points(config: Any) -> int:
    """Every point on offer: `choice_worth` per choice question (1, unless part marks are on),
    `max_marks` per written one."""
    return sum(
        max_marks(q) if is_written(q) else choice_worth(q, config) for q in questions(config)
    )


def points(value: float) -> int | float:
    """A points figure as shown and stored: rounded to `MARK_PLACES`, and a plain int when it is
    whole (so 7.0 reads "7" and sums like 0.1 + 0.2 don't leak float noise)."""
    rounded = round(float(value), MARK_PLACES)
    return int(rounded) if rounded.is_integer() else rounded


def tally(details: Any) -> tuple[int | float, int]:
    """(earned, possible) points from an attempt's stored per-question results. A choice question
    is a bool, or `{kind: "choice", marks, max}` with part marks; a written one is
    `{marks, max, comment}`, where marks may be a decimal (2.5). Old attempts are all bools, so
    they read exactly as before."""
    earned: float = 0
    possible = 0
    for item in details if isinstance(details, list) else []:
        if isinstance(item, bool):
            possible += 1
            earned += int(item)
        elif isinstance(item, dict):
            possible += int(item.get("max") or 0)
            earned += float(item.get("marks") or 0)
    return points(earned), possible


def _choices(question: dict[str, Any]) -> list[str]:
    raw = question.get("choices")
    return [str(c) for c in raw] if isinstance(raw, list) else []


def required_points(total: int, threshold: float) -> int:
    """How many of `total` points must be earned to pass. Compared in whole percent, the way
    the pass mark is shown and typed: with a 67% pass mark, 2 of 3 (66.7%) passes."""
    if total <= 0:
        return 0
    target = round(threshold * 100)
    for needed in range(total + 1):
        if round(needed / total * 100) >= target:
            return needed
    return total


def required_correct(config: Any) -> int:
    """How many questions must be right to pass (for "you need 4"), for a quiz of choice
    questions: the same rule as `required_points` with one point each."""
    return required_points(len(questions(config)), pass_threshold(config))


# ------------------------------------------------------------ what learners see


def learner_view(config: Any) -> dict[str, Any]:
    """Everything a learner needs to answer — never the answer key or the
    explanations. A scheduled quiz's questions are not part of it: they are handed out only when
    an attempt starts (`progress.runs`), so they can't be read before the quiz opens."""
    plan = schedule(config)
    if plan.any:
        view: dict[str, Any] = {
            "questions": [],
            "scheduled": True,
            "schedule": plan.payload(),
            "question_count": len(questions(config)),
            "points": total_points(config),
            "pass_threshold": pass_threshold(config),
        }
    else:
        view = {"questions": learner_questions(config), "pass_threshold": pass_threshold(config)}
    # Results are then in points, not questions. Which questions are worth more isn't said: that
    # would tell how many options are correct.
    if part_marks(config):
        view[PART_MARKS] = True
    # Only what the learner is told about: nothing here mentions the leave count.
    if exam_mode(config):
        view["no_copy_paste"] = True
    return view


def learner_questions(config: Any) -> list[dict[str, Any]]:
    """The questions as a learner sees them: text and choices, never the key."""
    out: list[dict[str, Any]] = []
    for q in questions(config):
        if is_written(q):
            out.append(
                {
                    "text": q.get("text", ""),
                    "type": WRITTEN,
                    "choices": [],
                    "multiple": False,
                    "max_marks": max_marks(q),
                }
            )
        else:
            # Unchanged from before written questions existed: no `type` key.
            out.append(
                {"text": q.get("text", ""), "choices": _choices(q), "multiple": is_multiple(q)}
            )
    return out


# ------------------------------------------------------------------ authoring


def check_complete(config: Any) -> list[str]:
    """Cross-checks the JSON Schema can't express; strict (publishable) only."""
    problems: list[str] = []
    for number, question in enumerate(questions(config), start=1):
        prefix = f"Question {number}"
        if not str(question.get("text", "")).strip():
            problems.append(f"{prefix} needs some text.")
        if is_written(question):
            value = question.get("max_marks")
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_MARKS:
                problems.append(f"{prefix} needs marks: a whole number from 1 to {MAX_MARKS}.")
            reference = question.get("reference_answer")
            if not isinstance(reference, str) or not reference.strip():
                problems.append(
                    f"{prefix} needs a reference answer, so whoever marks it knows what "
                    "to look for."
                )
            continue
        choices = _choices(question)
        if len(choices) < 2:
            problems.append(f"{prefix} needs at least 2 choices.")
        if any(not c.strip() for c in choices):
            problems.append(f"{prefix} has an empty choice.")
        correct = correct_choices(question)
        if not correct:
            problems.append(f"{prefix} needs a correct answer.")
        elif any(c >= len(choices) for c in correct):
            problems.append(f"{prefix} has a correct answer that isn’t one of its choices.")
    problems.extend(schedule_problems(config))
    if has_written(config):
        from apps.manual_sim import eligibility

        if not eligibility.someone_can_rate():
            problems.append(
                "No one can mark the written questions yet. Give someone the Mentor role "
                "(or another role that may rate submissions) in Admin → Roles."
            )
    return problems


# -------------------------------------------------------------------- judging


def validate_answers(config: Any, answers: Any) -> list[Any]:
    """Normalise a submission to one sorted list of choice indexes per choice question (and the
    trimmed text for a written one), or raise `InvalidAnswers` with a sentence the learner can
    read."""
    qs = questions(config)
    if not isinstance(answers, list) or len(answers) != len(qs):
        raise InvalidAnswers("Answer every question before you submit.")
    normalised: list[Any] = []
    written_chars = 0
    for number, (question, picked) in enumerate(zip(qs, answers, strict=True), start=1):
        if is_written(question):
            if not isinstance(picked, str) or not picked.strip():
                raise InvalidAnswers(f"Question {number} hasn’t been answered.")
            text = picked.strip()
            if len(text) > MAX_WRITTEN_CHARS:
                raise InvalidAnswers(
                    f"Question {number}: keep your answer to "
                    f"{MAX_WRITTEN_CHARS:,} characters or fewer."
                )
            written_chars += len(text)
            if written_chars > MAX_WRITTEN_TOTAL_CHARS:
                raise InvalidAnswers(
                    f"Your written answers are too long together. Keep them to "
                    f"{MAX_WRITTEN_TOTAL_CHARS:,} characters or fewer."
                )
            normalised.append(text)
            continue
        if not isinstance(picked, list) or not picked:
            raise InvalidAnswers(f"Question {number} hasn’t been answered.")
        if not all(isinstance(p, int) and not isinstance(p, bool) for p in picked):
            raise InvalidAnswers(f"Question {number} has an invalid answer.")
        unique = sorted(set(picked))
        if unique[0] < 0 or unique[-1] >= len(_choices(question)):
            raise InvalidAnswers(f"Question {number} has an invalid answer.")
        if not is_multiple(question) and len(unique) != 1:
            raise InvalidAnswers(f"Question {number} takes a single answer.")
        normalised.append(unique)
    return normalised


def score(config: Any, answers: list[list[int]]) -> ScoreResult:
    """All-or-nothing per question (the picked set must equal the correct set), except that with
    part marks on a multiple-answer question earns one mark per correct option picked, and none if
    a wrong one is (`choice_detail`). Without part marks every question is worth 1, so this is
    the number of questions right, as it always was."""
    qs = questions(config)
    results = [choice_detail(q, picked, config) for q, picked in zip(qs, answers, strict=True)]
    earned = int(sum(detail_marks(r)[0] for r in results))
    total = sum(choice_worth(q, config) for q in qs)
    needed = required_points(total, pass_threshold(config))
    return ScoreResult(
        score=earned / total if total else 0.0,
        correct=earned,
        total=total,
        passed=total > 0 and earned >= needed,
        needed=needed,
        results=results,
    )


def judge(config: Any, raw_answers: Any) -> tuple[ScoreResult, list[list[int]]]:
    """Validate then score one submission (the registry's `score` hook). Not for a quiz with
    written questions: a person marks those (see `choice_part`)."""
    if has_written(config):
        raise ValueError("A quiz with written questions is marked by a person.")
    answers = validate_answers(config, raw_answers)
    return score(config, answers), answers


def choice_part(
    config: Any, answers: list[Any]
) -> tuple[int, int, list[bool | dict[str, Any] | None]]:
    """The auto-scored half of a mixed attempt: (points earned, points on offer from the choice
    questions, one entry per question: the `choice_detail` of a choice question, None for a
    written one, which is marked later)."""
    earned = possible = 0
    results: list[bool | dict[str, Any] | None] = []
    for question, answer in zip(questions(config), answers, strict=True):
        if is_written(question):
            results.append(None)
            continue
        detail = choice_detail(question, answer, config)
        results.append(detail)
        possible += choice_worth(question, config)
        earned += int(detail_marks(detail)[0])
    return earned, possible, results


def review(config: Any, result: ScoreResult, *, reveal: bool) -> list[dict[str, Any]]:
    """Per-question feedback. `reveal` is the only switch that lets the answer
    key and explanations out (see the reveal policy in progress.services)."""
    items: list[dict[str, Any]] = []
    for question, detail in zip(questions(config), result.results, strict=True):
        item: dict[str, Any] = {"correct": detail_correct(detail)}
        if isinstance(detail, dict):
            earned, possible = detail_marks(detail)
            item["marks"], item["max"] = points(earned), possible
        if reveal:
            item["correct_answers"] = correct_choices(question)
            explanation = question.get("explanation")
            if isinstance(explanation, str) and explanation.strip():
                item["explanation"] = explanation
        items.append(item)
    return items


def review_attempt(
    config: Any, answers: list[Any], details: list[Any], *, reveal: bool, pending: bool = False
) -> list[dict[str, Any]]:
    """Per-question feedback for a quiz with written questions. `details` lines up with the
    questions: a bool (or None while pending) for a choice question, `{marks, max, comment}` for a
    written one once it has been marked. `reveal` is, as ever, the only switch that lets the answer
    key, reference answer and explanations out."""
    items: list[dict[str, Any]] = []
    for index, question in enumerate(questions(config)):
        detail = details[index] if index < len(details) else None
        answer = answers[index] if index < len(answers) else None
        item: dict[str, Any]
        if is_written(question):
            item = {
                "kind": WRITTEN,
                "answer": answer if isinstance(answer, str) else "",
                "max": max_marks(question),
                "marks": None,
                "comment": "",
                "pending": pending,
            }
            if isinstance(detail, dict):
                item.update(
                    marks=detail.get("marks"), comment=detail.get("comment") or "", pending=False
                )
            if reveal:
                item["reference_answer"] = str(question.get("reference_answer") or "")
                item["key_points"] = str(question.get("key_points") or "")
        else:
            # While written answers are being marked, nothing says how the choice questions went:
            # the learner gets one score, once it is all marked.
            item = {"kind": "choice", "correct": None if pending else detail_correct(detail)}
            if isinstance(detail, dict) and not pending:
                earned, possible = detail_marks(detail)
                item["marks"], item["max"] = points(earned), possible
            if reveal:
                item["correct_answers"] = correct_choices(question)
        if reveal:
            explanation = question.get("explanation")
            if isinstance(explanation, str) and explanation.strip():
                item["explanation"] = explanation
        items.append(item)
    return items
