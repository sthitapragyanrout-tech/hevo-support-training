"""Any change to who holds which role, or to what a role allows, empties the per-request
permission cache (`rbac.forget`), wherever it is made: the console, the emergency Django Admin,
`seed_roles`, or a role being deleted (its assignments go with it)."""

from __future__ import annotations

from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from . import rbac
from .models import Role, RoleAssignment


@receiver(post_save, sender=RoleAssignment, dispatch_uid="rbac_forget_assignment_saved")
@receiver(post_delete, sender=RoleAssignment, dispatch_uid="rbac_forget_assignment_deleted")
@receiver(post_delete, sender=Role, dispatch_uid="rbac_forget_role_deleted")
def _assignment_changed(sender, **kwargs) -> None:
    rbac.forget()


@receiver(m2m_changed, sender=Role.permissions.through, dispatch_uid="rbac_forget_role_perms")
def _role_permissions_changed(sender, action: str, **kwargs) -> None:
    if action in ("post_add", "post_remove", "post_clear"):
        rbac.forget()
