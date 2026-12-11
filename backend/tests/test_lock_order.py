"""The lock-order checker (apps/lockorder.py) and the list of places that take row locks."""

import re
import threading
from pathlib import Path

import pytest
from django.db import transaction

from apps import lockorder

pytestmark = pytest.mark.django_db


def test_ascending_levels_pass_and_a_lower_level_after_a_higher_one_raises():
    with transaction.atomic():
        lockorder.take(lockorder.COURSE)
        lockorder.take(lockorder.ENROLLMENT)
        lockorder.take(lockorder.ENROLLMENT)  # more rows at the same level: fine
        lockorder.take(lockorder.PROGRESS)
        with pytest.raises(lockorder.LockOrderError, match="Enrollment after ActivityProgress"):
            lockorder.take(lockorder.ENROLLMENT)


def test_skipping_levels_is_fine():
    with transaction.atomic():
        lockorder.take(lockorder.QUIZ)
        lockorder.take(lockorder.MEDIA)


def test_a_new_transaction_starts_from_nothing():
    with transaction.atomic():
        lockorder.take(lockorder.PROGRESS)
    with transaction.atomic():
        lockorder.take(lockorder.COURSE)  # a fresh transaction: no complaint
        assert lockorder.held() == [lockorder.COURSE]


def test_a_rolled_back_transaction_is_forgotten_too():
    with pytest.raises(RuntimeError), transaction.atomic():
        lockorder.take(lockorder.PROGRESS)
        raise RuntimeError
    with transaction.atomic():
        lockorder.take(lockorder.COURSE)


def test_savepoints_keep_what_the_outer_transaction_holds():
    with transaction.atomic():
        lockorder.take(lockorder.PROGRESS)
        with transaction.atomic():  # a savepoint: the outer locks are still held
            pass
        with pytest.raises(lockorder.LockOrderError):
            lockorder.take(lockorder.COURSE)


def test_nested_inner_block_counts_toward_the_outer_transaction():
    with transaction.atomic():
        with transaction.atomic():
            lockorder.take(lockorder.PROGRESS)
        # The savepoint ended, the transaction didn't: its lock is still held.
        with pytest.raises(lockorder.LockOrderError):
            lockorder.take(lockorder.ENROLLMENT)


def test_threads_are_kept_apart():
    seen = []

    def other():
        try:
            with transaction.atomic():
                lockorder.take(lockorder.COURSE)  # this thread holds nothing yet
                seen.append(lockorder.held())
        finally:
            from django.db import connection

            connection.close()

    with transaction.atomic():
        lockorder.take(lockorder.PROGRESS)
        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert lockorder.held() == [lockorder.PROGRESS]
    assert seen == [[lockorder.COURSE]]


def test_shared_quiz_lock_is_recorded():
    from apps.progress import locks

    with transaction.atomic():
        locks.quiz_shared(1)
        assert lockorder.held() == [lockorder.QUIZ]
        with pytest.raises(lockorder.LockOrderError):
            lockorder.take(lockorder.ENROLLMENT)


# Every place in the app that takes row locks, and the level it takes them at. A new
# `select_for_update` / `FOR SHARE` / `FOR UPDATE` anywhere else fails this test: decide its
# level in apps/lockorder.py and add a `lockorder.take` before it.
APPS = Path(__file__).resolve().parent.parent / "apps"
LOCKING = re.compile(r"\.select_for_update\(|FOR SHARE|FOR UPDATE")


def _sites() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(APPS.rglob("*.py")):
        if "migrations" in path.parts or path.name == "lockorder.py":
            continue
        rel = str(path.relative_to(APPS))
        for line in path.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"""'):
                continue
            if LOCKING.search(line):
                found[rel] = found.get(rel, 0) + 1
    return found


def test_every_lock_is_on_the_list():
    from tests.lock_sites import SITES

    assert _sites() == SITES


def test_every_locking_file_checks_the_order():
    for rel in _sites():
        text = (APPS / rel).read_text()
        assert "lockorder.take(" in text or "locks." in rel, rel
