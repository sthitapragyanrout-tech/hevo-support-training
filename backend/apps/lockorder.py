"""The one order in which a transaction takes row locks.

Two transactions that lock the same rows in opposite orders can wait on each other forever
(Postgres then kills one of them). So every row lock in the app is taken in this order, and a
transaction may skip a level but never go back up to a lower one:

    COURSE → (CERT_POLICY) → ENROLLMENT → (CERTIFICATE) → LIVE_SESSION → RULES
      → QUIZ (the first copy of a quiz: exclusive for admin changes, shared for learners)
      → QUIZ_SETTINGS → (SIM_CASE → TICKET_SESSION → QUIZ_REVIEW) → PROGRESS
      → (ATTEMPT → VIDEO_WATCH)
      → MEDIA → TICKETS (scenarios, imports, the LLM budget)

Rows a transaction has just inserted itself don't count: nobody else can be waiting on them.
Within one level, rows are locked in primary-key order.

`take(level)` is called right before each lock. In production it does nothing. With
`settings.LOCK_ORDER_CHECK` on (the test settings), it remembers the levels taken in the current
transaction, per thread and per database connection, and raises `LockOrderError` the moment a
lower level is asked for after a higher one, so a wrong order fails a test instead of
deadlocking in production once in a while.
"""

from __future__ import annotations

import threading

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connections

COURSE = 10
CERT_POLICY = 15
ENROLLMENT = 20
CERTIFICATE = 25
LIVE_SESSION = 30
RULES = 40
QUIZ = 50
QUIZ_SETTINGS = 60
SIM_CASE = 63
TICKET_SESSION = 64
QUIZ_REVIEW = 66
DEBUG_LAB = 68
PROGRESS = 70
ATTEMPT = 73
VIDEO_WATCH = 76
MEDIA = 80
TICKETS = 90

NAMES = {
    COURSE: "Course",
    CERT_POLICY: "CertificatePolicy",
    ENROLLMENT: "Enrollment",
    CERTIFICATE: "Certificate",
    LIVE_SESSION: "LiveSession",
    RULES: "access rules",
    QUIZ: "quiz (first copy)",
    QUIZ_SETTINGS: "quiz visibility/schedule",
    SIM_CASE: "SimCase/SimSubmission",
    TICKET_SESSION: "SimSession (practice ticket)",
    QUIZ_REVIEW: "QuizReview",
    DEBUG_LAB: "DebugLabResult",
    PROGRESS: "ActivityProgress",
    ATTEMPT: "ActivityAttempt",
    VIDEO_WATCH: "VideoWatch",
    MEDIA: "MediaAsset",
    TICKETS: "practice tickets",
}


class LockOrderError(AssertionError):
    pass


_state = threading.local()


def _held(using: str) -> list[int]:
    by_alias = getattr(_state, "held", None)
    if by_alias is None:
        by_alias = _state.held = {}
    return by_alias.setdefault(using, [])


def _keys(using: str) -> set:
    by_alias = getattr(_state, "keys", None)
    if by_alias is None:
        by_alias = _state.keys = {}
    return by_alias.setdefault(using, set())


def _forget(using: str) -> None:
    _held(using).clear()
    _keys(using).clear()


def _base(using: str) -> int:
    return getattr(_state, "base", {}).get(using, 0)


def set_base(using: str = DEFAULT_DB_ALIAS) -> None:
    """Tests: the transactions the test framework itself opened around a test are not the
    app's; a transaction of the app's ends when the depth drops back to here."""
    base = getattr(_state, "base", None)
    if base is None:
        base = _state.base = {}
    base[using] = len(connections[using].atomic_blocks)
    _forget(using)


def take(level: int, using: str = DEFAULT_DB_ALIAS, *, keys=None) -> None:
    """About to lock rows at `level`: check the order (tests only).

    `keys` name the rows (e.g. `[("course", 7)]`). Locking rows this transaction already holds
    again is harmless (it waits for nobody), so it is never an order problem."""
    if not getattr(settings, "LOCK_ORDER_CHECK", False):
        return
    if not _installed:  # any process with the check on (a test's real worker, too)
        install()
    if not connections[using].in_atomic_block:
        return
    if keys is not None:
        keys = set(keys)
        if not keys:  # no rows to lock: nothing to wait for, so no order to keep
            return
        if keys <= _keys(using):
            return
        _keys(using).update(keys)
    held = _held(using)
    if held and level < max(held):
        top = max(held)
        raise LockOrderError(
            f"Lock order: asked for {NAMES.get(level, level)} after {NAMES.get(top, top)} "
            f"in the same transaction (held: {[NAMES.get(h, h) for h in held]})."
        )
    held.append(level)


def held(using: str = DEFAULT_DB_ALIAS) -> list[int]:
    return list(_held(using))


_installed = False


def install() -> None:
    """Tests: forget a transaction's levels when it ends (commit or rollback)."""
    global _installed
    if _installed:
        return
    from django.db.transaction import Atomic

    original = Atomic.__exit__

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return original(self, exc_type, exc_value, traceback)
        finally:
            using = self.using or DEFAULT_DB_ALIAS
            if len(connections[using].atomic_blocks) <= _base(using):
                _forget(using)

    Atomic.__exit__ = __exit__  # type: ignore[method-assign]

    # A test case's own transactions (Django's TestCase wraps each test in one) are the
    # framework's, not the app's: the app's transactions start above them.
    from django.test.testcases import TestCase

    enter = TestCase._enter_atomics.__func__  # type: ignore[attr-defined]
    leave = TestCase._rollback_atomics.__func__  # type: ignore[attr-defined]

    def _enter_atomics(cls):
        atomics = enter(cls)
        for using in atomics:
            set_base(using)
        return atomics

    def _rollback_atomics(cls, atomics):
        leave(cls, atomics)
        for using in atomics:
            set_base(using)

    TestCase._enter_atomics = classmethod(_enter_atomics)  # type: ignore[attr-defined]
    TestCase._rollback_atomics = classmethod(_rollback_atomics)  # type: ignore[attr-defined]
    _installed = True
