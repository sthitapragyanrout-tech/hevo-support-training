"""
The one seam every authorization decision — Django admin and, from M2 on,
the DRF API — funnels through. See docs/architecture.md §11.

Permissions are read directly from `Role.permissions` for every role the
user holds (via `RoleAssignment`) — not from `user.has_perm()`/Django
Groups. `has_perm()` has exactly one caller in this codebase (this file);
everything else (admin, DRF) calls `can()` directly, so there's no need for
a custom authentication backend just to make `has_perm()` itself resolve
role permissions — this is simpler and touches nothing else.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from django.contrib.auth.models import Permission

from .models import Role

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.db import models

    from .models import User

# The §11 seed role matrix, translated into Django permission codenames
# ("<app_label>.<codename>"). Only the M1-relevant permissions are mapped —
# rating/reporting/escalation permissions get added here as their owning
# apps (assessment, enrollment, ...) land in later milestones.
ROLE_PERMISSIONS: dict[str, list[str]] = {
    Role.Name.LEARNER: [],
    Role.Name.TRAINER: [
        "catalog.author_content",
        "progress.view_results",
        "progress.manage_attempts",
        "manual_sim.rate_submissions",
        "manual_sim.manage_reviews",
        "enrollment.manage_enrollments",
        "live.manage_sessions",
    ],
    Role.Name.MENTOR: ["manual_sim.rate_submissions"],
    Role.Name.ADMIN: [
        "catalog.author_content",
        "catalog.publish_courseversion",
        "accounts.manage_users",
        "accounts.manage_roles",
        "progress.view_results",
        "progress.manage_attempts",
        "progress.view_integrity",
        "progress.manage_exams",
        "progress.mark_complete",
        "audit.view_audit",
        "manual_sim.rate_submissions",
        "manual_sim.manage_reviews",
        "enrollment.manage_enrollments",
        "live.manage_sessions",
    ],
}


# Every action the SPA may need to know about, so the session can tell the UI
# what the signed-in user is allowed to do (the server remains the authority:
# each endpoint still calls `can()` itself).
KNOWN_ACTIONS: tuple[str, ...] = (
    "catalog.author_content",
    "catalog.publish_courseversion",
    "accounts.manage_users",
    "accounts.manage_roles",
    "progress.view_results",
    "progress.manage_attempts",
    "progress.view_integrity",
    "progress.manage_exams",
    "progress.mark_complete",
    "audit.view_audit",
    "manual_sim.rate_submissions",
    "manual_sim.manage_reviews",
    "enrollment.manage_enrollments",
    "live.manage_sessions",
)


# What each action means, in plain words, for the role matrix in the console.
ACTION_LABELS: dict[str, tuple[str, str]] = {
    "catalog.author_content": ("Author courses", "Create and edit courses in Studio."),
    "catalog.publish_courseversion": (
        "Publish courses",
        "Publish a submitted course so learners can see it.",
    ),
    "accounts.manage_users": (
        "Manage users",
        "Create, edit and deactivate users; reset passwords; unlock accounts.",
    ),
    "accounts.manage_roles": (
        "Manage roles",
        "Assign roles to users and change what each role may do.",
    ),
    "progress.view_results": ("View learner results", "See learners' progress and quiz scores."),
    "progress.manage_attempts": (
        "Reset quiz attempts",
        "Let a learner retake a quiz by clearing their attempts.",
    ),
    "progress.view_integrity": (
        "View quiz integrity",
        "See how often a learner left an exam-mode quiz (switched tab or window) while taking it.",
    ),
    "progress.manage_exams": (
        "Manage exams",
        "Let one learner start a scheduled quiz outside its window, or give them more time.",
    ),
    "progress.mark_complete": (
        "Mark lessons complete",
        "Mark a lesson's videos and readings complete for learners, so the next lesson opens. "
        "Quizzes and other assessed work are left for them to do.",
    ),
    "audit.view_audit": ("View the audit log", "See who changed what in the console."),
    "manual_sim.rate_submissions": (
        "Rate submissions",
        "Rate the mentor-rated simulations and mark the written quiz answers of learners "
        "assigned to you and the shared review pool.",
    ),
    "manual_sim.manage_reviews": (
        "Manage reviews",
        "Reassign reviews, extend deadlines, waive or close cases, and rate any submission "
        "or written quiz answer.",
    ),
    "enrollment.manage_enrollments": (
        "Manage enrollments",
        "Enroll learners on courses and programs, assign mentors, move them to a newer version.",
    ),
    "live.manage_sessions": (
        "Run live sessions",
        "Schedule live sessions and add their links and recordings. A trainer manages the "
        "sessions they lead; an admin manages all of them.",
    ),
}

# Actions an Admin must always keep, or nobody could fix a mistake.
ADMIN_LOCKED_ACTIONS: tuple[str, ...] = (
    "accounts.manage_users",
    "accounts.manage_roles",
    "manual_sim.manage_reviews",
    "enrollment.manage_enrollments",
)


# Permissions read once per request: {user id: their actions}. Only inside a request (see
# `PermissionCacheMiddleware`); everywhere else (tasks, commands, shells, direct calls in tests)
# there is no cache and every check reads the database. Any change to who holds which role, or to
# what a role allows, empties it (see `forget` and the receivers in `apps.accounts.signals`), so
# a change made earlier in the same request is seen by the checks after it.
_request_cache: ContextVar[dict[int, frozenset[str]] | None] = ContextVar(
    "rbac_request_cache", default=None
)


@contextmanager
def request_scope() -> Iterator[None]:
    """A fresh, empty permission cache for the length of one request."""
    token = _request_cache.set({})
    try:
        yield
    finally:
        _request_cache.reset(token)


def forget() -> None:
    """Drop every permission read so far in this request (a role or assignment changed)."""
    cache = _request_cache.get()
    if cache is not None:
        cache.clear()


class PermissionCacheMiddleware:
    """Gives each request its own permission cache (see `request_scope`)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with request_scope():
            return self.get_response(request)


def _effective_permissions(user: User) -> frozenset[str]:
    """Union of `Role.permissions` (as "<app_label>.<codename>" strings)
    across every role `user` holds via `RoleAssignment`. Read once per request.
    """
    cache = _request_cache.get()
    if cache is not None and user.pk in cache:
        return cache[user.pk]
    pairs = Permission.objects.filter(role__assignments__user=user).values_list(
        "content_type__app_label", "codename"
    )
    found = frozenset(f"{app_label}.{codename}" for app_label, codename in pairs)
    if cache is not None:
        cache[user.pk] = found
    return found


def can(user: User | AnonymousUser, action: str, obj: models.Model | None = None) -> bool:
    """Return whether `user` may perform `action` (a Django permission
    codename, e.g. "catalog.author_content"), optionally scoped to `obj`.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if action not in _effective_permissions(user):
        return False
    if obj is None:
        return True
    return _scope_check(user, action, obj)


def _scope_check(user: User, action: str, obj: models.Model) -> bool:
    """Object-level scoping on top of the global permission check.

    M1 has nothing to scope against yet. There are two independent axes
    this will eventually cover, neither built out: (a) Group-based
    org-unit isolation — once some model carries a `group` FK, check
    `obj.group is None or obj.group == user.group`; (b) relational
    assignment scoping (e.g. a Mentor rating only their assigned
    trainees) — once `MentorAssignment` exists (M2), check a matching row
    exists. Until then this always returns True once the caller already
    holds the global permission. Intentionally a real function (not
    inlined into `can()`) so those follow-ups are one-function changes,
    not new call sites everywhere. See
    tests/test_rbac.py::test_can_scope_check_is_currently_a_noop.
    """
    return True


def capabilities_for(user: User) -> list[str]:
    """The known actions `user` may perform — for the SPA to show/hide UI."""
    return [action for action in KNOWN_ACTIONS if can(user, action)]
