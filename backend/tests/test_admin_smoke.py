import pytest
from django.urls import reverse

from apps.catalog.models import Activity, ContentNode, Course, CourseVersion

pytestmark = pytest.mark.django_db


class TestAdminChangelistsAndAddViewsLoad:
    @pytest.mark.parametrize(
        "url_name",
        [
            "admin:catalog_contentnode_changelist",
            "admin:catalog_courseversion_changelist",
            "admin:catalog_courseversion_add",
            "admin:accounts_user_changelist",
            "admin:accounts_role_changelist",
            "admin:accounts_role_add",
            "admin:accounts_roleassignment_changelist",
            "admin:accounts_roleassignment_add",
            "admin:media_pipeline_mediaasset_changelist",
            "admin:progress_videowatch_changelist",
            "admin:bot_sim_scenario_changelist",
            "admin:bot_sim_simsession_changelist",
            "admin:bot_sim_llmcall_changelist",
            "admin:manual_sim_simsubmission_changelist",
            "admin:manual_sim_simcase_changelist",
            "admin:manual_sim_mentorassignment_changelist",
            "admin:manual_sim_rubricscore_changelist",
            "admin:manual_sim_submissionfile_changelist",
        ],
    )
    def test_returns_200(self, admin_client, url_name):
        response = admin_client.get(reverse(url_name))
        assert response.status_code == 200


class TestPublishFromTheAdmin:
    """Course content is built in Studio (the Django Admin shows it read-only; see
    test_admin_content_readonly). Publishing a version from the admin still works."""

    def test_admin_can_publish_a_version_once(self, admin_client):
        from apps.catalog import services

        course = Course.objects.create(slug="admin-flow-course")
        cv = CourseVersion.objects.create(course=course, version=1)
        root = ContentNode.objects.create(
            course_version=cv, kind=ContentNode.Kind.COURSE, title="Root Course", slug="root"
        )
        segment = services.add_node(root, title="Segment 1")
        topic = services.add_node(segment, title="Topic 1")
        Activity.objects.create(
            content_node=topic,
            activity_type=Activity.ActivityType.READING,
            title="Read the docs",
            config={"source_url": "https://example.com"},
        )

        changelist_url = reverse("admin:catalog_courseversion_changelist")
        response = admin_client.post(
            changelist_url,
            {"action": "publish_selected", "_selected_action": [cv.id]},
            follow=True,
        )
        assert response.status_code == 200
        cv.refresh_from_db()
        assert cv.state == CourseVersion.State.PUBLISHED
        assert cv.published_at is not None
        assert cv.published_by is not None

        # Re-publishing the same version is rejected (no state change).
        admin_client.post(
            changelist_url,
            {"action": "publish_selected", "_selected_action": [cv.id]},
            follow=True,
        )
        cv.refresh_from_db()
        assert cv.state == CourseVersion.State.PUBLISHED  # unchanged, not errored-into a new state
