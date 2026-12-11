"""The live-session row lock (level `LIVE_SESSION`, after courses and enrollments).

Material, recording and group writes take it, so they queue per session. Paths that also change
who sees what (create, edit, delete, groups) take the course and the affected enrollments first.
"""

from __future__ import annotations

from apps import lockorder

from .models import LiveSession


def session(session_id: int) -> LiveSession:
    lockorder.take(lockorder.LIVE_SESSION, keys=[("live_session", session_id)])
    return LiveSession.objects.select_for_update(no_key=True).get(pk=session_id)


def sessions(session_ids) -> dict[int, LiveSession]:
    """Lock several sessions (id order) and return them fresh."""
    ids = sorted(set(session_ids))
    if not ids:
        return {}
    lockorder.take(lockorder.LIVE_SESSION, keys=[("live_session", i) for i in ids])
    return {
        s.pk: s
        for s in LiveSession.objects.select_for_update(no_key=True)
        .filter(pk__in=ids)
        .order_by("pk")
    }
