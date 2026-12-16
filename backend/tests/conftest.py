import pytest
from django.contrib.auth.models import Permission

from apps.accounts.models import Role, RoleAssignment, User
from apps.accounts.rbac import ROLE_PERMISSIONS


@pytest.fixture(autouse=True, scope="session")
def _lock_order():
    """Check the lock order (apps/lockorder.py) in every test."""
    from apps import lockorder

    lockorder.install()


@pytest.fixture
def make_role_user(db):
    """Factory fixture: make_role_user("trainer") -> a User holding that
    role, with its ROLE_PERMISSIONS attached directly to the Role, mirroring
    what the `seed_roles` management command does in real environments.
    """

    def _make(role_name: str, **user_kwargs) -> User:
        role, _ = Role.objects.get_or_create(name=role_name)

        perms = []
        for codename in ROLE_PERMISSIONS.get(role_name, []):
            app_label, codename_only = codename.split(".", 1)
            perms.append(
                Permission.objects.get(content_type__app_label=app_label, codename=codename_only)
            )
        role.permissions.set(perms)

        defaults = {
            "username": f"{role_name}_user",
            "email": f"{role_name}@example.com",
        }
        defaults.update(user_kwargs)
        user = User.objects.create_user(password="testpass123", **defaults)
        RoleAssignment.objects.create(user=user, role=role)
        return user

    return _make


@pytest.fixture
def media_dirs(tmp_path, settings):
    """A private media folder and broker folder for one test."""
    root = tmp_path / "media"
    broker = tmp_path / "broker"
    for sub in ("queue", "control", "processed"):
        (broker / sub).mkdir(parents=True)
    settings.MEDIA_ROOT = str(root)
    settings.CELERY_BROKER_FOLDER = str(broker)
    return root


@pytest.fixture(scope="session")
def sample_clip(tmp_path_factory):
    """One 2-second clip shared by the whole run (ffmpeg only runs once)."""
    from tests.media_helpers import HAVE_FFMPEG, make_clip

    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg/ffprobe are not installed")
    return make_clip(tmp_path_factory.mktemp("clips") / "sample.mp4")


@pytest.fixture(autouse=True)
def _enroll_on_first_use(request, monkeypatch):
    """Most tests are about something other than enrollment and were written when every
    learner could open every published course. For them, a person who touches a published
    course is enrolled on it (pinned to that version) the first time, through the real rows
    and the real `can_use`. Tests of enrollment itself (marked `real_enrollment`) get none of
    this, and so see the real rule."""
    if request.node.get_closest_marker("real_enrollment"):
        return
    from django.utils import timezone

    from apps.catalog.models import CourseVersion
    from apps.enrollment import access
    from apps.enrollment.models import Enrollment

    real_can_use = access.can_use
    real_usable = access.usable_versions

    def can_use(user, version):
        if (
            getattr(user, "is_authenticated", False)
            and version.state == CourseVersion.State.PUBLISHED
            and version.course.archived_at is None
        ):
            row, _ = Enrollment.objects.get_or_create(
                user=user,
                course=version.course,
                defaults={"version": version, "enrolled_at": timezone.now()},
            )
            if row.version_id == version.pk and row.state == Enrollment.State.ACTIVE:
                return True  # what the real rule says, for one query instead of two
        return real_can_use(user, version)

    def usable_versions(user):
        everything_published = CourseVersion.objects.filter(
            course__archived_at__isnull=True,
            root_node__isnull=False,
            state=CourseVersion.State.PUBLISHED,
        )
        return everything_published | real_usable(user)

    monkeypatch.setattr(access, "can_use", can_use)
    monkeypatch.setattr(access, "usable_versions", usable_versions)


@pytest.fixture(autouse=True)
def _dashboard_parity(request):
    """With DASHBOARD_PARITY=1: after every database test, the Dashboard's batched summaries
    (`dashboard.summaries`) must equal working each enrollment out on its own, for whatever the
    test left behind (P2's exact-parity check, run across the whole suite's states)."""
    yield
    import os

    if not os.environ.get("DASHBOARD_PARITY"):
        return
    if not (
        request.node.get_closest_marker("django_db")
        or {"db", "transactional_db"} & set(request.fixturenames)
    ):
        return
    from django.db import connection

    if connection.needs_rollback:
        return
    from apps.progress import dashboard, summary

    try:
        found = list(dashboard.enrollments())
    except RuntimeError:  # no database access in this test
        return
    if not found:
        return
    batched = dashboard.summaries(found)
    one_by_one = [summary.course_summary(e.user, e) for e in found]
    for e, b, o in zip(found, batched, one_by_one, strict=True):
        assert b == o, f"Dashboard batch differs for enrollment {e.pk}:\n{b}\n!=\n{o}"
    if os.environ["DASHBOARD_PARITY"] == "count":
        with open(os.environ.get("DASHBOARD_PARITY_LOG", "/dev/null"), "a") as log:
            log.write(f"{request.node.nodeid} {len(found)}\n")
