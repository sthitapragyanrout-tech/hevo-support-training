from rest_framework import serializers

from apps.activities.registry import is_completable, learner_config, validate_config

from .models import Activity, ContentNode, CourseVersion


class ActivitySummarySerializer(serializers.ModelSerializer):
    """The learner's view of an activity. `config` is an allow-list per type
    (see `registry.learner_config`): a reading's link yes, a quiz's answer key
    never. `completable` says whether the learner can finish it today."""

    config = serializers.SerializerMethodField()
    completable = serializers.SerializerMethodField()

    class Meta:
        model = Activity
        fields = [
            "id",
            "activity_type",
            "title",
            "is_required",
            "points",
            "order",
            "max_attempts",
            "config",
            "completable",
        ]

    def get_config(self, obj: Activity) -> dict:
        # A scheduled quiz's times as they apply now: an admin may have moved them since the
        # version was published (`progress.schedules`).
        from apps.progress import schedules

        return learner_config(obj.activity_type, schedules.effective_config(obj))

    def get_completable(self, obj: Activity) -> bool:
        return is_completable(obj.activity_type, obj.config)


class AuthoringActivitySerializer(serializers.ModelSerializer):
    """What an author sees: the full config, plus whether it still needs setup."""

    needs_setup = serializers.SerializerMethodField()
    completable = serializers.SerializerMethodField()
    schedule_set_by_admin = serializers.SerializerMethodField()

    class Meta:
        model = Activity
        fields = [
            "id",
            "activity_type",
            "title",
            "config",
            "schedule_set_by_admin",
            "completable",
            "is_required",
            "points",
            "max_attempts",
            "mastery_threshold",
            "order",
            "needs_setup",
        ]

    def get_completable(self, obj: Activity) -> bool:
        return is_completable(obj.activity_type, obj.config)

    def get_schedule_set_by_admin(self, obj: Activity) -> bool:
        """A scheduled quiz whose times an admin has set on its results page: the times in its
        settings are not the ones used."""
        from apps.activities import quiz
        from apps.progress import schedules

        if obj.activity_type != "mcq" or not quiz.is_scheduled(obj.config):
            return False
        return obj.pk in schedules.overrides([obj.pk])

    def get_needs_setup(self, obj: Activity) -> bool:
        return bool(validate_config(obj.activity_type, obj.config, strict=True))


class CourseSummarySerializer(serializers.ModelSerializer):
    """One row in the learner's course list. The title/description live on
    the root ContentNode, not on CourseVersion itself.
    """

    title = serializers.CharField(source="root_node.title")
    description = serializers.CharField(source="root_node.description")

    class Meta:
        model = CourseVersion
        fields = ["id", "course_id", "title", "description", "version", "published_at"]


def _locked(item: dict) -> dict:
    """A quiz an admin hid, for a learner who has attempted it: it shows as it was, with no
    questions and nothing to start (`progress.concealed`)."""
    config = dict(item.get("config") or {})
    count = config.get("question_count")
    if count is None:
        count = len(config.get("questions") or [])
    config.update({"questions": [], "locked_by_admin": True, "question_count": count})
    return {**item, "config": config}


def build_course_tree(
    course_version: CourseVersion,
    *,
    authoring: bool = False,
    hide_node_ids: frozenset[int] = frozenset(),
    hide_activity_ids: frozenset[int] = frozenset(),
    locked_activity_ids: frozenset[int] = frozenset(),
) -> dict:
    """Assemble the nested tree in Python from two queries (all nodes +
    their activities) instead of a recursive serializer, which would issue
    one query per node. Node counts are tens to low hundreds, so a single
    payload is the right shape for a sidebar-style tree UI.

    `authoring=True` is for the Studio only: it includes each activity's
    `config` (never sent to learners — an MCQ's config holds the answers)
    and each node's `order`/`slug`.

    `hide_node_ids` are modules switched off for this learner: they (and everything under them)
    are left out, so the sidebar, the landing page and the progress figures all agree. Lessons
    and quizzes hidden until they open (`progress.concealed`) are left out the same way.
    """
    activity_serializer = AuthoringActivitySerializer if authoring else ActivitySummarySerializer
    nodes = list(
        ContentNode.objects.filter(course_version=course_version).prefetch_related("activities")
    )  # Meta.ordering = ["order", "id"] already orders siblings

    by_parent: dict[int | None, list[dict]] = {}
    root: dict | None = None
    for node in nodes:
        if node.id in hide_node_ids:
            continue
        payload = {
            "id": node.id,
            "kind": node.kind,
            "title": node.title,
            "slug": node.slug,
            "description": node.description,
            "is_required": node.is_required,
            "estimated_minutes": node.estimated_minutes,
            "activities": [
                _locked(item) if item["id"] in locked_activity_ids else item
                for item in activity_serializer(
                    [a for a in node.activities.all() if a.pk not in hide_activity_ids], many=True
                ).data
            ],
            "children": [],
        }
        if authoring:
            payload["order"] = node.order
        by_parent.setdefault(node.parent_id, []).append(payload)
        if node.id == course_version.root_node_id:
            root = payload

    def attach(payload: dict) -> None:
        payload["children"] = by_parent.get(payload["id"], [])
        for child in payload["children"]:
            attach(child)

    if root is not None:
        attach(root)

    return {
        "id": course_version.id,
        "course_id": course_version.course_id,
        "version": course_version.version,
        "published_at": course_version.published_at,
        "learning_order": course_version.learning_order,
        "root": root,
    }
