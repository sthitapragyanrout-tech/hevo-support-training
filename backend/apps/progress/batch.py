"""Many learners' course summaries at once (the admin Dashboard), with the same code as one.

`summary.course_summary` works out one enrollment with ~30 queries. For a list of enrollments
that is ~30 x N. Here the same functions run unchanged, but while a `Batch` is current they read:

* **what every learner on a version shares** (the course tree, its weeks, its sessions, its
  certificate policy...) through `shared`: the real function runs once per version (or per
  version and setting) and every later learner gets its answer;
* **each learner's own rows** (lessons done, quiz attempts, practice tickets, mentor-rated
  work, videos, module switch-offs, certificates...) from one query per kind for everyone,
  loaded up front by `load`;
* anything not covered here (a quiz with a retake to work out, a hidden quiz's rules, a timed
  attempt to settle first) the ordinary way, as a counted **fallback**.

The per-learner functions stay the source of truth: without a batch nothing changes. While the
rows are worked out, any query that is neither a shared load nor a fallback is counted as
`unexpected`, and refused under `BATCH_STRICT` (the tests), so a new query on the way can't
quietly bring back one query per learner.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from django.conf import settings
from django.db import connection

log = logging.getLogger(__name__)

MISSING: Any = object()

_current: ContextVar[Batch | None] = ContextVar("progress_batch", default=None)


class UnexpectedQuery(AssertionError):
    pass


class Batch:
    def __init__(self) -> None:
        #: (user id, version id) -> the active Enrollment (user and program loaded)
        self.enrollments: dict[tuple[int, int], Any] = {}
        self.rows: dict[str, dict[Any, Any]] = defaultdict(dict)
        self.memo: dict[tuple, Any] = {}
        self.shared_loads: Counter[str] = Counter()
        self.fallbacks: Counter[str] = Counter()
        self.unexpected: list[str] = []
        self._allowed = 0

    # ------------------------------------------------------------------ reading

    def get(self, kind: str, key: Any, default: Any = MISSING) -> Any:
        """A preloaded value; `default` (MISSING) when this kind/key wasn't loaded."""
        table = self.rows.get(kind)
        if table is None:
            return MISSING
        return table.get(key, default)

    def enrollment(self, user_id: Any, version_id: int):
        return self.enrollments.get((user_id, version_id))

    @contextmanager
    def allowed(self) -> Iterator[None]:
        self._allowed += 1
        try:
            yield
        finally:
            self._allowed -= 1

    def shared(self, key: tuple, load: Callable[[], Any]) -> Any:
        if key not in self.memo:
            self.shared_loads[key[0]] += 1
            with self.allowed():
                self.memo[key] = load()
        return self.memo[key]

    # ------------------------------------------------------------------ the guard

    def _guard(self, execute, sql, params, many, context):
        if not self._allowed:
            self.unexpected.append(sql)
            if getattr(settings, "BATCH_STRICT", False):
                raise UnexpectedQuery(f"A per-learner query while working out the batch: {sql}")
            log.warning("progress batch: unexpected query: %s", sql[:300])
        return execute(sql, params, many, context)

    @contextmanager
    def computing(self) -> Iterator[None]:
        """Work rows out with this batch current; queries are watched (see the module doc)."""
        token = _current.set(self)
        try:
            with connection.execute_wrapper(self._guard):
                yield
        finally:
            _current.reset(token)

    def report(self) -> dict[str, Any]:
        return {
            "shared_loads": dict(self.shared_loads),
            "fallbacks": dict(self.fallbacks),
            "unexpected": len(self.unexpected),
        }


def current() -> Batch | None:
    return _current.get()


def shared(name: str, key: Any, load: Callable[[], Any]) -> Any:
    """`load()`, or its answer for the same `key` when a batch is current."""
    b = _current.get()
    if b is None:
        return load()
    return b.shared((name, key), load)


@contextmanager
def fallback(name: str) -> Iterator[None]:
    """Work something out the ordinary way (its queries are allowed and counted)."""
    b = _current.get()
    if b is None:
        yield
        return
    b.fallbacks[name] += 1
    with b.allowed():
        yield


# ---------------------------------------------------------------------- loading


def load(enrollments: list) -> Batch:
    """One query per kind of row for every learner in `enrollments` (active enrollments with
    `user`, `course`, `program` and `version` loaded)."""
    from apps.bot_sim.models import SimSession
    from apps.catalog.models import Activity, ContentNode
    from apps.certification.models import Certificate
    from apps.enrollment import access as enrollment_access
    from apps.enrollment.models import ModuleExclusion
    from apps.live.models import SessionExclusion
    from apps.manual_sim.models import QuizReview, SimCase, SimSubmission

    from .models import ActivityAttempt, ActivityProgress, LessonCompletion, VideoWatch

    b = Batch()
    for e in enrollments:
        b.enrollments[(e.user_id, e.version_id)] = e
    users = sorted({e.user_id for e in enrollments})
    versions = sorted({e.version_id for e in enrollments})
    courses = sorted({e.course_id for e in enrollments})
    pairs = set(b.enrollments)
    by_pk = {e.pk: e for e in enrollments}

    def group(kind: str, rows, key, value=lambda r: r, *, pairs_only=True) -> None:
        table: dict[Any, list] = defaultdict(list)
        for r in rows:
            k = key(r)
            if pairs_only and k not in pairs:
                continue
            table[k].append(value(r))
        b.rows[kind] = table

    def every(kind: str, empty=list) -> None:
        """Learners with no rows of this kind have an empty answer, not a missing one."""
        table = b.rows[kind]
        for pair in pairs:
            table.setdefault(pair, empty())

    group(
        "completions",
        LessonCompletion.objects.filter(
            user_id__in=users, node__course_version_id__in=versions
        ).values_list("user_id", "node__course_version_id", "node_id", "provisional"),
        key=lambda r: (r[0], r[1]),
        value=lambda r: (r[2], r[3]),
    )
    every("completions")

    progress = list(
        ActivityProgress.objects.filter(
            user_id__in=users, activity__content_node__course_version_id__in=versions
        ).values_list(
            "user_id",
            "activity__content_node__course_version_id",
            "activity_id",
            "state",
            "run_started_at",
            "run_deadline",
            "unlocked_until",
            "run_paused_at",
            "run_last_end",
            "activity__content_node__kind",
            "activity__content_node__parent_id",
            "activity__content_node__parent__parent_id",
        )
    )
    group("progress_rows", progress, key=lambda r: (r[0], r[1]), value=lambda r: tuple(r[2:9]))
    every("progress_rows")
    b.rows["progress_state"] = {(r[0], r[2]): r[3] for r in progress if (r[0], r[1]) in pairs}
    # (user, version) -> [(node kind, parent, grandparent)] of what they have touched
    group("touched", progress, key=lambda r: (r[0], r[1]), value=lambda r: tuple(r[9:12]))
    every("touched")
    group(
        "completed_parents",
        LessonCompletion.objects.filter(
            user_id__in=users, node__course_version_id__in=versions, node__kind="topic"
        ).values_list("user_id", "node__course_version_id", "node__parent_id"),
        key=lambda r: (r[0], r[1]),
        value=lambda r: r[2],
    )
    every("completed_parents")

    # Each quiz's config (its question bank) once, shared by every row that needs it, rather
    # than copied into every attempt row. Only quizzes' configs are read (`schedules.may_schedule`).
    configs = dict(
        Activity.objects.filter(
            content_node__course_version_id__in=versions, activity_type="mcq"
        ).values_list("pk", "config")
    )
    group(
        "attempts",
        ActivityAttempt.objects.filter(
            user_id__in=users, activity__content_node__course_version_id__in=versions
        )
        .order_by("activity_id", "number")
        .values_list(
            "user_id",
            "activity__content_node__course_version_id",
            "activity_id",
            "score",
            "activity__max_attempts",
            "activity__activity_type",
            "results_published_at",
            "submitted_at",
            "id",
        ),
        key=lambda r: (r[0], r[1]),
        # (activity, score, limit, type, config, published, submitted, id), as before
        value=lambda r: (*r[2:6], configs.get(r[2]), *r[6:]),
    )
    every("attempts")
    group(
        "reviews_waiting",
        QuizReview.objects.filter(
            user_id__in=users,
            activity__content_node__course_version_id__in=versions,
            state=QuizReview.State.SUBMITTED,
        ).values_list(
            "user_id",
            "activity__content_node__course_version_id",
            "activity_id",
            "activity__max_attempts",
        ),
        key=lambda r: (r[0], r[1]),
        value=lambda r: (r[2], r[3], configs.get(r[2])),
    )
    every("reviews_waiting")
    group(
        "watch",
        VideoWatch.objects.filter(
            user_id__in=users, activity__content_node__course_version_id__in=versions
        ).values_list(
            "user_id",
            "activity__content_node__course_version_id",
            "activity_id",
            "credited_seconds",
            "duration",
            "last_position",
        ),
        key=lambda r: (r[0], r[1]),
        value=lambda r: tuple(r[2:]),
    )
    every("watch")
    group(
        "sim_sessions",
        SimSession.objects.filter(
            user_id__in=users,
            preview=False,
            activity__content_node__course_version_id__in=versions,
        )
        .order_by("started_at", "id")
        .values_list(
            "user_id",
            "activity__content_node__course_version_id",
            "activity_id",
            "id",
            "state",
            "abandon_reason",
        ),
        key=lambda r: (r[0], r[1]),
        value=lambda r: tuple(r[2:]),
    )
    every("sim_sessions")

    cases = list(
        SimCase.objects.filter(
            user_id__in=users, activity__content_node__course_version_id__in=versions
        )
        .select_related("user", "activity", "activity__content_node")
        .prefetch_related("submissions")
    )
    group("cases", cases, key=lambda c: (c.user_id, c.activity.content_node.course_version_id))
    every("cases")
    group(
        "feedback",
        SimSubmission.objects.filter(
            case__user_id__in=users,
            case__activity__content_node__course_version_id__in=versions,
            state=SimSubmission.State.RATED,
        )
        .order_by("case__activity_id", "revision")
        .values_list(
            "case__user_id",
            "case__activity__content_node__course_version_id",
            "case__activity_id",
            "overall_comment",
            "rated_at",
        ),
        key=lambda r: (r[0], r[1]),
        value=lambda r: tuple(r[2:]),
    )
    every("feedback")

    group(
        "exclusions",
        ModuleExclusion.objects.filter(enrollment_id__in=list(by_pk)).values_list(
            "enrollment__user_id", "enrollment__version_id", "node_id", "node__kind"
        ),
        key=lambda r: (r[0], r[1]),
        value=lambda r: (r[2], r[3]),
    )
    b.rows["exclusions"] = enrollment_access.with_empty_modules(
        {pair: {pk for pk, _ in rows} for pair, rows in b.rows["exclusions"].items()},
        {
            pk
            for rows in b.rows["exclusions"].values()
            for pk, kind in rows
            if kind == ContentNode.Kind.TOPIC
        },
    )
    every("exclusions", frozenset)

    certificates: dict[tuple[int, int], Any] = {}
    for cert in Certificate.objects.filter(
        user_id__in=users, course_id__in=courses, revoked_at__isnull=True
    ):  # Meta ordering: newest first, so the first seen is what `.first()` gives
        certificates.setdefault((cert.user_id, cert.course_id), cert)
    b.rows["certificate"] = certificates

    off: dict[int, set[int]] = defaultdict(set)
    for eid, sid in SessionExclusion.objects.filter(enrollment_id__in=list(by_pk)).values_list(
        "enrollment_id", "session_id"
    ):
        off[eid].add(sid)
    b.rows["sessions_off"] = {pk: frozenset(off.get(pk, ())) for pk in by_pk}
    return b


def settle_expired(enrollments: list) -> int:
    """Timed quiz attempts whose time ran out, for these learners: settled first, exactly as
    their course page would (`services.course_progress`), so what is loaded after is current."""
    from django.utils import timezone

    from . import runs
    from .models import ActivityProgress

    pairs = {(e.user_id, e.version_id) for e in enrollments}
    now = timezone.now()
    due = ActivityProgress.objects.filter(
        user_id__in={u for u, _ in pairs},
        activity__content_node__course_version_id__in={v for _, v in pairs},
        run_started_at__isnull=False,
        run_paused_at__isnull=True,
        run_deadline__lt=now - runs.GRACE,
    ).values_list("user_id", "activity__content_node__course_version_id")
    users = sorted({u for u, v in due if (u, v) in pairs})
    if not users:
        return 0
    from apps.accounts.models import User

    for user in User.objects.filter(pk__in=users):
        runs.finalize_expired(user=user, now=now)
    return len(users)


def preloaded(kind: str, key: Any) -> Any:
    """The current batch's preloaded `kind` rows for `key`, or MISSING (no batch, or not loaded:
    the caller reads them itself)."""
    b = _current.get()
    if b is None:
        return MISSING
    return b.get(kind, key)
