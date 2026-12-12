"""P1: permissions are read once per request, and any change to roles empties that cache at once."""

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts import admin_services
from apps.accounts.models import Role, RoleAssignment
from apps.accounts.rbac import can, capabilities_for, request_scope

pytestmark = pytest.mark.django_db

PUBLISH = "catalog.publish_courseversion"


def _perm_reads(ctx) -> int:
    return sum(1 for q in ctx.captured_queries if "auth_permission" in q["sql"])


def test_several_checks_in_one_request_read_permissions_once(make_role_user):
    admin = make_role_user("admin")
    with request_scope(), CaptureQueriesContext(connection) as ctx:
        for _ in range(5):
            assert can(admin, PUBLISH)
        capabilities_for(admin)
    assert _perm_reads(ctx) == 1


def test_outside_a_request_every_check_reads_fresh(make_role_user):
    admin = make_role_user("admin")
    with CaptureQueriesContext(connection) as ctx:
        can(admin, PUBLISH)
        can(admin, PUBLISH)
    assert _perm_reads(ctx) == 2


def test_nothing_carries_over_to_the_next_request(make_role_user):
    admin = make_role_user("admin")
    with request_scope():
        assert can(admin, PUBLISH)
    RoleAssignment.objects.filter(user=admin).update(role=Role.objects.create(name="empty"))
    with request_scope():  # `update` sends no signal: only a new request sees it
        assert not can(admin, PUBLISH)


def test_own_role_change_is_seen_later_in_the_same_request(make_role_user):
    admin = make_role_user("admin")
    make_role_user("learner")  # the learner role exists
    keeper = make_role_user("admin", username="keeper", email="keeper@example.com")
    with request_scope():
        assert can(admin, PUBLISH)
        admin_services.set_roles(keeper, admin, ["learner"])
        assert not can(admin, PUBLISH)


def test_another_users_change_is_seen_in_the_same_request(make_role_user):
    admin = make_role_user("admin")
    other = make_role_user("learner")
    with request_scope():
        assert not can(other, PUBLISH)
        RoleAssignment.objects.create(user=other, role=Role.objects.get(name="admin"))
        assert can(other, PUBLISH)
        RoleAssignment.objects.filter(user=other, role__name="admin").delete()
        assert not can(other, PUBLISH)
        assert can(admin, PUBLISH)


def test_a_role_permission_edit_is_seen_in_the_same_request(make_role_user):
    admin = make_role_user("admin")
    role = Role.objects.get(name="admin")
    perm = Permission.objects.get(
        content_type__app_label="catalog", codename="publish_courseversion"
    )
    with request_scope():
        assert can(admin, PUBLISH)
        role.permissions.remove(perm)
        assert not can(admin, PUBLISH)
        role.permissions.add(perm)
        assert can(admin, PUBLISH)
        role.permissions.clear()
        assert not can(admin, PUBLISH)


def test_deleting_a_role_is_seen_in_the_same_request(make_role_user):
    admin = make_role_user("admin")
    with request_scope():
        assert can(admin, PUBLISH)
        Role.objects.get(name="admin").delete()
        assert not can(admin, PUBLISH)


def test_django_admin_role_screens_empty_the_cache(make_role_user, client):
    """The emergency Django Admin edits roles and assignments through ordinary saves and deletes,
    so the same receivers fire."""
    from django.contrib.admin.sites import site

    from apps.accounts.admin import RoleAssignmentAdmin

    admin = make_role_user("admin")
    model_admin = RoleAssignmentAdmin(RoleAssignment, site)
    with request_scope():
        assert can(admin, PUBLISH)
        model_admin.delete_queryset(None, RoleAssignment.objects.filter(user=admin))
        assert not can(admin, PUBLISH)
        row = RoleAssignment(user=admin, role=Role.objects.get(name="admin"))
        model_admin.save_model(None, row, None, False)
        assert can(admin, PUBLISH)
        model_admin.delete_model(None, row)
        assert not can(admin, PUBLISH)


def test_a_request_reads_permissions_once(make_role_user, client):
    admin = make_role_user("admin")
    client.force_login(admin)
    client.get("/api/v1/auth/session/")
    with CaptureQueriesContext(connection) as ctx:
        assert client.get("/api/v1/auth/session/").status_code == 200
    assert _perm_reads(ctx) == 1


def test_a_role_change_through_the_console_applies_to_the_next_request(make_role_user, client):
    admin = make_role_user("admin")
    keeper = make_role_user("admin", username="keeper", email="keeper@example.com")
    make_role_user("learner", username="l0", email="l0@example.com")
    client.force_login(admin)
    assert PUBLISH in client.get("/api/v1/auth/session/").json()["user"]["capabilities"]
    admin_services.set_roles(keeper, admin, ["learner"])
    assert PUBLISH not in client.get("/api/v1/auth/session/").json()["user"]["capabilities"]


def test_the_django_admin_role_form_empties_the_cache(make_role_user, rf):
    """`RoleAdmin` saves a role's permissions through its form (`save_related`): a check made
    after it in the same request sees the change."""
    from django.contrib.admin.sites import site
    from django.contrib.auth import get_user_model

    from apps.accounts.admin import RoleAdmin

    admin = make_role_user("admin")
    role = Role.objects.get(name="admin")
    root = get_user_model().objects.create_superuser("root", "root@e.com", "x")
    request = rf.post("/django-admin/")
    request.user = root
    model_admin = RoleAdmin(Role, site)
    Form = model_admin.get_form(request, role, change=True)
    kept = [
        p.pk
        for p in role.permissions.all()
        if f"{p.content_type.app_label}.{p.codename}" != PUBLISH
    ]
    data = {f: getattr(role, f) for f in Form.base_fields if f != "permissions"}
    data["permissions"] = kept
    with request_scope():
        assert can(admin, PUBLISH)
        form = Form(data=data, instance=role)
        assert form.is_valid(), form.errors
        model_admin.save_model(request, form.save(commit=False), form, True)
        model_admin.save_related(request, form, [], True)
        assert not can(admin, PUBLISH)
