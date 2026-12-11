"""Studio writers racing each other on one course (real competing transactions, Postgres only):
they all take the course lock first, so they run one after another and the order stays whole."""

import threading

import pytest
from django.db import connection

from apps.accounts.models import Role
from apps.catalog import services
from apps.catalog.models import ContentNode, CourseVersion

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor == "sqlite", reason="needs row locks"),
]


def run_together(jobs):
    results: list = [None] * len(jobs)
    barrier = threading.Barrier(len(jobs))

    def worker(i, job):
        try:
            barrier.wait()
            results[i] = ("ok", job())
        except services.AuthoringError as exc:
            results[i] = ("refused", exc)
        except Exception as exc:  # a crash is a failure, and says what it was
            results[i] = ("crashed", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@pytest.fixture
def draft(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="ana", email="ana@e.com")
    course = services.create_course(title="Course", user=author)
    version = services.open_version(course)
    mods = [services.add_node(version.root_node, title=f"M{i}") for i in range(3)]
    return {"course": course, "version": version, "root": version.root_node, "mods": mods}


def siblings(parent):
    return list(
        ContentNode.objects.filter(parent=parent)
        .order_by("order", "id")
        .values_list("title", "order", "slug")
    )


def whole(parent):
    rows = siblings(parent)
    assert [o for _, o, _ in rows] == list(range(len(rows)))
    assert len({s for _, _, s in rows}) == len(rows)
    return [t for t, _, _ in rows]


@pytest.mark.parametrize("round_", range(3))
def test_inserts_at_the_same_place_all_land_with_a_whole_order(draft, round_):
    after = draft["mods"][0].pk
    jobs = [
        lambda i=i: services.add_node(draft["root"], title="Same title", after=after)
        for i in range(5)
    ]
    results = run_together(jobs)
    assert [k for k, _ in results] == ["ok"] * 5, results
    found = whole(draft["root"])
    assert found[0] == "M0" and found[1:6] == ["Same title"] * 5 and found[6:] == ["M1", "M2"]


@pytest.mark.parametrize("round_", range(3))
def test_an_insert_and_a_reorder_at_once(draft, round_):
    reversed_ids = [m.pk for m in reversed(draft["mods"])]
    results = run_together(
        [
            lambda: services.add_node(draft["root"], title="New", after=draft["mods"][0].pk),
            lambda: services.reorder_children(draft["root"], reversed_ids),
        ]
    )
    kinds = [k for k, _ in results]
    assert "crashed" not in kinds, results
    found = whole(draft["root"])
    if kinds == ["ok", "ok"]:  # the reorder went first, then the insert after M0
        assert found == ["M2", "M1", "M0", "New"]
    else:  # the insert went first; the reorder no longer lists every item and is refused
        assert kinds[1] == "refused" and found == ["M0", "New", "M1", "M2"]


@pytest.mark.parametrize("round_", range(3))
def test_an_insert_and_a_delete_at_once(draft, round_):
    results = run_together(
        [
            lambda: services.add_node(draft["root"], title="New", after=draft["mods"][2].pk),
            lambda: services.delete_node(draft["mods"][1]),
        ]
    )
    assert [k for k, _ in results] == ["ok", "ok"], results
    assert whole(draft["root"]) == ["M0", "M2", "New"]


@pytest.mark.parametrize("round_", range(3))
def test_an_insert_and_a_publish_at_once(draft, make_role_user, round_):
    admin = make_role_user(Role.Name.ADMIN, username=f"adm{round_}", email=f"adm{round_}@e.com")
    version = CourseVersion.objects.get(pk=draft["version"].pk)
    results = run_together(
        [
            lambda: services.add_node(draft["root"], title="New", after=draft["mods"][0].pk),
            lambda: version.publish(admin),
        ]
    )
    kinds = [k for k, _ in results]
    assert kinds[1] == "ok" and "crashed" not in kinds, results
    found = whole(draft["root"])
    if kinds[0] == "ok":  # landed before the publish: part of the published version
        assert found == ["M0", "New", "M1", "M2"]
    else:  # waited for the publish, then saw a published version and was refused
        assert isinstance(results[0][1], services.NotEditable)
        assert found == ["M0", "M1", "M2"]
