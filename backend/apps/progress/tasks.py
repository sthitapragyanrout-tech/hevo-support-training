"""Background jobs for progress. Driven by the database, so safe to run any time, more than once."""

from celery import shared_task

from . import runs


@shared_task(name="progress.finalize_expired", ignore_result=True)
def finalize_expired() -> int:
    """Submit every scheduled-quiz attempt whose time has run out (see `runs`)."""
    return runs.finalize_expired()
