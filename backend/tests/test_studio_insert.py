"""Studio: insert a module or lesson between existing ones (`after_id`), and the one locking
protocol every writer of a course's structure follows: the course lock first, then re-read and
check, then mend the order to 0..n-1 (keeping the order shown) and write."""

import json

import pytest
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps import lockorder
from apps.accounts.models import Role
from apps.catalog import services
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.progress import weeks
from apps.progress.models import LessonCompletion, ModuleWeek

pytestmark = pytest.mark.django_db


@pytest.fixture
def draft(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="ana", email="ana@e.com")
    course = services.create_course(title="Course", user=author)
    version = services.open_version(course)
    mods = [services.add_node(version.root_node, title=f"M{i}") for i in range(3)]
    return {"author": author, "course": course, "version": version, "mods": mods}


def titles(parent):
    return list(
        ContentNode.objects.filter(parent=parent)
        .order_by("order", "id")
        .values_list("title", flat=True)
    )


def orders(parent):
    return list(
        ContentNode.objects.filter(parent=parent)
        .order_by("order", "id")
        .values_list("order", flat=True)
    )


def create(client, draft, **body):
    client.force_login(draft["author"])
    return client.post(
        reverse("authoring_api:node-create", args=[draft["course"].pk]),
        json.dumps({"parent": draft["version"].root_node.pk, "title": "New", **body}),
        content_type="application/json",
    )


class TestWhereItGoes:
    def test_after_a_sibling_first_and_at_the_end(self, client, draft):
        root = draft["version"].root_node
        a = draft["mods"][0]
        assert create(client, draft, title="After M0", after_id=a.pk).status_code == 201
        assert create(client, draft, title="First", after_id=None).status_code == 201
        assert create(client, draft, title="Last").status_code == 201
        assert titles(root) == ["First", "M0", "After M0", "M1", "M2", "Last"]
        assert orders(root) == [0, 1, 2, 3, 4, 5]

    def test_a_lesson_between_lessons(self, client, draft):
        mod = draft["mods"][0]
        one = services.add_node(mod, title="L1")
        services.add_node(mod, title="L2")
        client.force_login(draft["author"])
        reply = client.post(
            reverse("authoring_api:node-create", args=[draft["course"].pk]),
            json.dumps({"parent": mod.pk, "title": "L1.5", "after_id": one.pk}),
            content_type="application/json",
        )
        assert reply.status_code == 201 and reply.json()["kind"] == "topic"
        assert titles(mod) == ["L1", "L1.5", "L2"]

    def test_an_item_from_somewhere_else_is_refused(self, client, draft):
        lesson = services.add_node(draft["mods"][1], title="Elsewhere")
        reply = create(client, draft, after_id=lesson.pk)
        assert reply.status_code == 400
        assert titles(draft["version"].root_node) == ["M0", "M1", "M2"]

    def test_duplicate_and_missing_numbers_are_mended_in_the_order_shown(self, draft):
        root = draft["version"].root_node
        a, b, c = draft["mods"]
        ContentNode.objects.filter(pk=a.pk).update(order=4)
        ContentNode.objects.filter(pk=b.pk).update(order=4)  # a duplicate (a, b by id)
        ContentNode.objects.filter(pk=c.pk).update(order=9)  # and a gap
        services.add_node(root, title="Between", after=a.pk)
        assert titles(root) == ["M0", "Between", "M1", "M2"]
        assert orders(root) == [0, 1, 2, 3]

    def test_slugs_never_collide(self, draft):
        root = draft["version"].root_node
        one = services.add_node(root, title="M0", after=None)
        two = services.add_node(root, title="M0", after=one.pk)
        assert len({n.slug for n in ContentNode.objects.filter(parent=root)}) == 5
        assert one.slug != two.slug

    @pytest.mark.parametrize(
        "state", [CourseVersion.State.IN_REVIEW, CourseVersion.State.PUBLISHED]
    )
    def test_only_a_draft_takes_inserts(self, draft, state):
        CourseVersion.objects.filter(pk=draft["version"].pk).update(state=state)
        # The object in hand still says draft: what is stored now is what counts.
        with pytest.raises(services.NotEditable):
            services.add_node(draft["version"].root_node, title="X", after=None)
        assert titles(draft["version"].root_node) == ["M0", "M1", "M2"]


class TestNothingElseMoves:
    def test_progress_stays_on_the_same_items(self, draft, make_role_user):
        lesson = services.add_node(draft["mods"][1], title="L")
        learner = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
        done = LessonCompletion.objects.create(
            user=learner, node=lesson, completed_at=timezone.now()
        )
        services.add_node(draft["version"].root_node, title="New", after=None)
        done.refresh_from_db()
        assert done.node_id == lesson.pk
        assert ContentNode.objects.get(pk=lesson.pk).parent_id == draft["mods"][1].pk

    def test_an_inserted_module_takes_the_week_of_the_one_before(self, draft):
        a, b, c = draft["mods"]
        for mod, week in ((a, 1), (b, 2), (c, 3)):
            ModuleWeek.objects.create(module=mod, week=week)
        after_b = services.add_node(draft["version"].root_node, title="After M1", after=b.pk)
        first = services.add_node(draft["version"].root_node, title="First", after=None)
        found = weeks.course_weeks(draft["version"])
        assert found[after_b.pk] == 2 and found[first.pk] == 1
        assert (found[a.pk], found[b.pk], found[c.pk]) == (1, 2, 3)  # nothing else moved
        assert ModuleWeek.objects.count() == 3


class TestTheLock:
    @pytest.mark.parametrize(
        "write",
        [
            "insert",
            "append",
            "delete",
            "reorder",
            "delete activity",
            "reorder activities",
            "add activity",
            "rename",
            "edit activity",
            "learning order",
            "submit",
        ],
    )
    def test_every_structure_writer_takes_the_course_lock_first(self, draft, write):
        root = draft["version"].root_node
        lesson = services.add_node(draft["mods"][0], title="L")
        acts = [
            Activity.objects.create(
                content_node=lesson,
                activity_type="reading",
                title=f"R{i}",
                config={"source_url": "https://x.io"},
                order=i,
            )
            for i in range(2)
        ]
        with transaction.atomic():
            assert lockorder.held() == []
            if write == "insert":
                services.add_node(root, title="X", after=draft["mods"][0].pk)
            elif write == "append":
                services.add_node(root, title="X")
            elif write == "delete":
                services.delete_node(draft["mods"][2])
            elif write == "reorder":
                services.reorder_children(root, [m.pk for m in reversed(draft["mods"])])
            elif write == "delete activity":
                services.delete_activity(acts[0])
            elif write == "add activity":
                services.add_activity(lesson, activity_type="reading", title="New")
            elif write == "rename":
                services.update_node(lesson, title="Renamed")
            elif write == "edit activity":
                services.update_activity(acts[0], title="Renamed")
            elif write == "learning order":
                services.set_learning_order(draft["version"], "sequential")
            elif write == "submit":
                with pytest.raises(services.InvalidOperation):  # the checklist: still empty
                    services.submit_for_publish(draft["version"], draft["author"])
            else:
                services.reorder_activities(lesson, [acts[1].pk, acts[0].pk])
            assert lockorder.held()[0] == lockorder.COURSE

    def test_a_stale_copy_doesnt_put_back_an_old_order_or_parent(self, draft):
        """A rename made with a copy read before a reorder writes the title only."""
        m0, m1, m2 = draft["mods"]
        stale = ContentNode.objects.get(pk=m0.pk)
        services.reorder_children(draft["version"].root_node, [m2.pk, m1.pk, m0.pk])
        services.update_node(stale, title="Renamed")
        m0.refresh_from_db()
        assert (m0.title, m0.order) == ("Renamed", 2)

        lesson = services.add_node(m0, title="L")
        a = services.add_activity(lesson, activity_type="reading", title="A")
        b = services.add_activity(lesson, activity_type="reading", title="B")
        stale_a = Activity.objects.get(pk=a.pk)
        services.reorder_activities(lesson, [b.pk, a.pk])
        services.update_activity(stale_a, title="A2")
        a.refresh_from_db()
        assert (a.title, a.order) == ("A2", 1)

    def test_writers_see_a_publish_that_finished_while_they_waited(self, draft, make_role_user):
        """The editable check reads what is stored, not the copy in hand."""
        admin = make_role_user(Role.Name.ADMIN, username="adm2", email="adm2@e.com")
        stale = CourseVersion.objects.get(pk=draft["version"].pk)
        lesson = services.add_node(draft["mods"][0], title="L")
        services.add_activity(lesson, activity_type="reading", title="R")
        draft["version"].publish(admin)
        lesson.course_version = stale  # as read before the publish
        with pytest.raises(services.NotEditable):
            services.add_activity(lesson, activity_type="reading", title="Late")
        with pytest.raises(services.NotEditable):
            services.update_node(lesson, title="Late")
        with pytest.raises(services.InvalidOperation):
            services.return_to_draft(stale)  # it's published now, not in review
        stale.refresh_from_db()
        assert stale.state == CourseVersion.State.PUBLISHED

    def test_publishing_takes_it_too(self, draft, make_role_user):
        admin = make_role_user(Role.Name.ADMIN, username="adm", email="adm@e.com")
        with transaction.atomic():
            draft["version"].publish(admin)
            assert lockorder.held()[0] == lockorder.COURSE
