"""`live 0003` forward and backward on a database holding a link, a recording and an activity
link: backward deletes exactly the activity links, prints how many, and needs no input; the
link and the recording come through unchanged, apart from the link's description, whose loss
is printed."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.live.models import LiveSession, SessionMaterial
from apps.media_pipeline.models import MediaAsset

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = [("live", "0002_grant_manage_sessions")]
AFTER = [("live", "0003_session_activity_links")]


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(target)


def test_backward_drops_only_activity_links_and_forward_again(make_role_user, capsys):
    author = make_role_user(Role.Name.TRAINER, username="ana", email="ana@e.com")
    course = catalog.create_course(title="C", user=author)
    version = catalog.open_version(course)
    lesson = catalog.add_node(catalog.add_node(version.root_node, title="M"), title="L")
    quiz = Activity.objects.create(
        content_node=lesson, activity_type="mcq", title="Q", config={"questions": []}
    )
    now = timezone.now()
    s = LiveSession.objects.create(
        course=course, title="S", starts_at=now, ends_at=now + timedelta(hours=1)
    )
    asset = MediaAsset.objects.create(
        original_name="x.mp4", size_bytes=1, status=MediaAsset.Status.READY, uploaded_by=author
    )
    link = SessionMaterial.objects.create(
        session=s,
        when="before",
        kind="link",
        title="Read",
        url="https://x.example",
        order=0,
        description="Before the call",
    )
    video = SessionMaterial.objects.create(
        session=s, when="after", kind="video", title="Rec", media_asset=asset, order=0
    )
    SessionMaterial.objects.create(
        session=s, when="after", kind="activity", title="Quiz", activity=quiz, order=1
    )
    kept = {
        m["id"]: m
        for m in SessionMaterial.objects.filter(pk__in=[link.pk, video.pk]).values(
            "id", "session_id", "when", "kind", "title", "url", "media_asset_id", "order"
        )
    }

    migrate(BEFORE)
    out = capsys.readouterr().out
    assert "deleted 1 session activity link(s)" in out
    # The description column goes with the rollback: said, not silent.
    assert "dropping 1 link description(s)" in out
    with connection.cursor() as cur:
        cur.execute(
            'SELECT id, session_id, "when", kind, title, url, media_asset_id, "order" '
            "FROM live_sessionmaterial ORDER BY id"
        )
        rows = cur.fetchall()
    assert [r[0] for r in rows] == sorted(kept)
    for r in rows:
        k = kept[r[0]]
        assert r[1:] == (
            k["session_id"],
            k["when"],
            k["kind"],
            k["title"],
            k["url"],
            k["media_asset_id"],
            k["order"],
        )

    migrate(AFTER)
    assert SessionMaterial.objects.count() == 2
    assert set(SessionMaterial.objects.values_list("description", flat=True)) == {""}
