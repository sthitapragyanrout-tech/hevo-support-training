"""`catalog/my-courses/` is the list, each course's tree and its progress in one response: exactly
what the three separate endpoints give, so a far-away browser needs one round trip, not two."""

import pytest
from django.urls import reverse

from tests.test_dashboard import world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


def get(client, user, name, *args):
    client.force_login(user)
    response = client.get(reverse(name, args=args))
    assert response.status_code == 200, response.content
    return response.json()


@pytest.mark.parametrize("who", ["ann", "bob", "cy", "author"])
def test_it_equals_the_three_separate_calls(client, world, who):  # noqa: F811
    user = world[who]
    bundle = get(client, user, "catalog_api:my-courses")
    listed = get(client, user, "catalog_api:course-list")
    assert [b["course"] for b in bundle] == listed
    for row in bundle:
        assert row["tree"] == get(client, user, "catalog_api:course-tree", row["course"]["id"])
        assert row["progress"] == get(client, user, "progress_api:course", row["course"]["id"])


def test_someone_with_no_courses_gets_an_empty_list(client, make_role_user):
    from apps.accounts.models import Role

    nobody = make_role_user(Role.Name.LEARNER, username="zed", email="zed@e.com")
    assert get(client, nobody, "catalog_api:my-courses") == []


def test_it_needs_a_signed_in_person(client):
    assert client.get(reverse("catalog_api:my-courses")).status_code in (401, 403)
