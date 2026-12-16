"""D1: course content is read-only in the Django Admin, for everyone (superusers included).
Studio is the one editing path, so every structure change goes through `catalog.services` under
the course lock, and no delete there can cut a copy chain or a session link."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.accounts.models import Role
from apps.catalog.models import Activity, ContentNode, CourseVersion
from tests.enrollment_helpers import course_with

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(make_role_user):
    return course_with(make_role_user)


@pytest.fixture
def author(make_role_user):
    user = make_role_user(Role.Name.TRAINER, username="ana", email="ana@e.com")
    user.is_staff = True  # even with the admin site open to them
    user.save(update_fields=["is_staff"])
    return user


@pytest.fixture(params=["superuser", "author"])
def who(request, client, author):
    if request.param == "superuser":
        user = get_user_model().objects.create_superuser("root", "root@e.com", "x")
    else:
        user = author
    client.force_login(user)
    client.kind = request.param
    return client


@pytest.fixture
def root(client):
    client.force_login(get_user_model().objects.create_superuser("root", "root@e.com", "x"))
    return client


def refused(response):
    """403 for a superuser; an author never gets into the emergency admin (sent to sign in)."""
    return response.status_code == 403 or (
        response.status_code == 302 and "/django-admin/login/" in response["Location"]
    )


def node_url(name, *args):
    return reverse(f"admin:catalog_contentnode_{name}", args=args)


def test_nobody_can_add_change_or_delete_items(who, world):
    first = world["first"]
    before = (first.title, first.order, first.parent_id)
    assert refused(who.get(node_url("add")))
    assert refused(who.post(node_url("add"), {"title": "X"}))
    assert refused(who.get(node_url("delete", first.pk)))
    assert refused(who.post(node_url("delete", first.pk), {"post": "yes"}))
    # The change page only shows it; posting changes nothing.
    who.post(node_url("change", first.pk), {"title": "Renamed", "order": 5})
    first.refresh_from_db()
    assert (first.title, first.order, first.parent_id) == before


def test_the_pages_still_show_everything_read_only(root, world):
    who = root
    listing = who.get(node_url("changelist"))
    assert listing.status_code == 200
    html = listing.content.decode()
    assert "Module" in html
    assert "tree-add-child" not in html  # no "+ add child" links
    assert 'value="delete_selected"' not in html
    page = who.get(node_url("change", world["first"].pk))
    assert page.status_code == 200
    body = page.content.decode()
    assert 'name="_save"' not in body
    assert "Read" in body  # its activities are listed
    assert 'name="activities-0-DELETE"' not in body
    assert 'name="activities-0-title"' not in body  # shown as text, not a field
    assert 'name="activities-MAX_NUM_FORMS" value="0"' in body  # nothing can be added


def test_bulk_delete_and_drag_sorting_are_gone(who, world):
    nodes = list(ContentNode.objects.filter(course_version=world["version"]).order_by("pk"))
    orders = [(n.pk, n.order) for n in nodes]
    who.post(
        node_url("changelist"),
        {"action": "delete_selected", "_selected_action": [n.pk for n in nodes], "post": "yes"},
    )
    # What drag sorting used to post to (the sortable package's endpoint).
    who.post(
        "/django-admin/catalog/contentnode/adminsortable2_update/",
        {"updatedItems": [[nodes[1].pk, 0]]},
    )
    assert [
        (n.pk, n.order)
        for n in ContentNode.objects.filter(course_version=world["version"]).order_by("pk")
    ] == orders
    assert Activity.objects.filter(content_node__course_version=world["version"]).count() == 3


def test_a_course_version_cannot_be_deleted_here(who, world):
    url = reverse("admin:catalog_courseversion_delete", args=[world["version"].pk])
    assert refused(who.post(url, {"post": "yes"}))
    if who.kind == "superuser":
        listing = who.get(reverse("admin:catalog_courseversion_changelist"))
        assert listing.status_code == 200
        assert 'value="delete_selected"' not in listing.content.decode()
    assert CourseVersion.objects.filter(pk=world["version"].pk).exists()


def test_a_course_version_form_is_read_only_and_none_can_be_added(root, world):
    version = world["version"]
    page = root.get(reverse("admin:catalog_courseversion_change", args=[version.pk]))
    assert page.status_code == 200
    html = page.content.decode()
    assert 'name="state"' not in html and 'name="root_node"' not in html
    # A hand-made post changes nothing either.
    root.post(
        reverse("admin:catalog_courseversion_change", args=[version.pk]),
        {"state": "draft", "version": 99, "learning_order": "sequential"},
    )
    version.refresh_from_db()
    assert (version.state, version.version) == (CourseVersion.State.PUBLISHED, 1)
    assert refused(root.get(reverse("admin:catalog_courseversion_add")))
    assert refused(root.post(reverse("admin:catalog_courseversion_add"), {"state": "draft"}))


def test_publish_selected_uses_the_checklist(root, make_role_user):
    from apps.catalog import services as catalog

    author = make_role_user(Role.Name.TRAINER, username="bea", email="bea@e.com")
    course = catalog.create_course(title="Empty", user=author)
    draft = catalog.open_version(course)
    assert draft is not None
    response = root.post(
        reverse("admin:catalog_courseversion_changelist"),
        {"action": "publish_selected", "_selected_action": [draft.pk]},
        follow=True,
    )
    assert "Add at least one module" in response.content.decode()
    draft.refresh_from_db()
    assert draft.state == CourseVersion.State.DRAFT
