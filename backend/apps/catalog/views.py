from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.enrollment import access

from .serializers import CourseSummarySerializer, build_course_tree


def _my_versions(user):
    # What a learner may open is decided in one place (`enrollment.access`): the version they
    # are enrolled on, plus — for authors — whatever is published. Drafts never appear here.
    return access.usable_versions(user).select_related("root_node", "course")


def _versions_for_list(user) -> list:
    """The courses this person may open, one version each: the one they are enrolled on, else
    (for an author) the published one. Newest first."""
    pinned = access.pinned_version_ids(user)
    chosen: dict[int, object] = {}
    for version in _my_versions(user).order_by("-version"):
        current = chosen.get(version.course_id)
        if current is None or (version.pk in pinned and current.pk not in pinned):  # type: ignore[attr-defined]
            chosen[version.course_id] = version
    return sorted(chosen.values(), key=lambda v: -v.pk)  # type: ignore[attr-defined]


def _tree_for(user, version) -> dict:
    """A version's nested tree as this person sees it."""
    from apps.progress import concealed, locks

    # Modules and lessons switched off for this learner are not part of their course, and a
    # quiz hidden from them isn't shown (with its lesson, if that holds nothing else). Read
    # under the course's quizzes' shared lock, so an admin hiding one can't land halfway.
    with locks.visibility_snapshot(version):
        hidden = access.disabled_node_ids(user, version)
        later = concealed.for_learner(user, version)
        # A module left with only hidden quizzes once its other lessons are off goes too.
        emptied = (
            concealed.whole_modules(version, later.lessons | hidden)
            if hidden and later.lessons
            else later.modules
        )
        return build_course_tree(
            version,
            hide_node_ids=hidden | later.lessons | emptied,
            hide_activity_ids=later.activities,
            locked_activity_ids=later.locked,
        )


class CourseListView(APIView):
    """GET /api/v1/catalog/courses/ — the courses this person may open, one version each:
    the one they are enrolled on, else (for an author) the published one."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        return Response(CourseSummarySerializer(_versions_for_list(request.user), many=True).data)


class MyCoursesView(APIView):
    """GET /api/v1/catalog/my-courses/ — the course list with each course's tree and progress,
    in one response. Exactly what `courses/`, `courses/<id>/` and `progress/courses/<id>/` give,
    so the My courses page needs one round trip after sign-in instead of two."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        from apps.progress import services as progress

        out = []
        for version in _versions_for_list(request.user):
            out.append(
                {
                    "course": CourseSummarySerializer(version).data,
                    "tree": _tree_for(request.user, version),
                    "progress": progress.course_progress(request.user, version.pk),  # type: ignore[attr-defined]
                }
            )
        return Response(out)


class CourseTreeView(APIView):
    """GET /api/v1/catalog/courses/<id>/ — the full nested tree for one version."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request, pk: int) -> Response:
        version = get_object_or_404(_my_versions(request.user), pk=pk)
        return Response(_tree_for(request.user, version))
