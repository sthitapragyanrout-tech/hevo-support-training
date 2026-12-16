"""Live sessions (`apps.live`): who sees them, who manages them, groups, switch-offs, materials
and recordings."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.enrollment import impact
from apps.enrollment.models import Enrollment, Program, ProgramCourse
from apps.live import access
from apps.live.models import LiveSession, SessionExclusion, SessionGroup, SessionMaterial
from apps.media_pipeline.models import MediaAsset
from tests import test_enrollment_modules as _base
from tests.enrollment_helpers import pin

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

world = _base.world


def group(world, name):
    program = Program.objects.create(name=name)
    ProgramCourse.objects.create(program=program, course=world["course"], order=0)
    return program


def when(hours: float) -> str:
    return (timezone.now() + timedelta(hours=hours)).isoformat()


@pytest.fixture
def setup(world, make_role_user):
    l1, l2 = group(world, "L1"), group(world, "L2")
    lea = pin(world["learner"], world["version"], program=l1)
    oth = pin(world["other"], world["version"], program=l2)
    trainer = make_role_user(Role.Name.TRAINER, username="tr", email="tr@e.com")
    return {**world, "l1": l1, "l2": l2, "lea": lea, "oth": oth, "trainer": trainer}


def create(client, user, setup, **body):
    client.force_login(user)
    data = {
        "course_id": setup["course"].pk,
        "title": "Kick-off",
        "starts_at": when(24),
        "ends_at": when(25),
        "group_ids": [],
        **body,
    }
    return client.post(reverse("console_api:live-sessions"), data, content_type="application/json")


def session_for(setup, groups=(), **fields) -> LiveSession:
    s = LiveSession.objects.create(
        course=setup["course"],
        title=fields.pop("title", "S"),
        starts_at=fields.pop("starts_at", timezone.now() + timedelta(hours=1)),
        ends_at=fields.pop("ends_at", timezone.now() + timedelta(hours=2)),
        **fields,
    )
    SessionGroup.objects.bulk_create(SessionGroup(session=s, program=g) for g in groups)
    return s


class TestWhoSees:
    @pytest.mark.parametrize("state", ["active", "withdrawn"])
    @pytest.mark.parametrize("groups", ["none", "mine", "other"])
    @pytest.mark.parametrize("off", [False, True])
    def test_the_matrix(self, setup, state, groups, off):
        lea = setup["lea"]
        Enrollment.objects.filter(pk=lea.pk).update(state=state)
        lea.refresh_from_db()
        names = {"none": [], "mine": [setup["l1"]], "other": [setup["l2"]]}[groups]
        s = session_for(setup, names, module=setup["mods"][2])
        if off:
            SessionExclusion.objects.create(enrollment=lea, session=s)
        expected = state == "active" and groups != "other" and not off
        assert access.can_see(setup["learner"], s) is expected
        assert (s in access.visible_sessions(lea)) is expected

    def test_the_module_never_decides(self, setup):
        from apps.enrollment import rules
        from apps.enrollment.models import ModuleOverride

        ModuleOverride.objects.create(
            enrollment=setup["lea"], module=setup["mods"][0], available=False
        )
        rules.refresh([setup["lea"]])
        s = session_for(setup, module=setup["mods"][0])
        assert access.can_see(setup["learner"], s)

    def test_learner_api_lists_only_theirs_and_hides_the_join_link_after_the_end(
        self, setup, client
    ):
        mine = session_for(setup, [setup["l1"]], title="Mine", join_url="https://meet.example/a")
        session_for(setup, [setup["l2"]], title="Theirs")
        over = session_for(
            setup,
            title="Over",
            join_url="https://meet.example/b",
            starts_at=timezone.now() - timedelta(hours=2),
            ends_at=timezone.now() - timedelta(seconds=1),
        )
        client.force_login(setup["learner"])
        got = client.get(reverse("live_api:course", args=[setup["course"].pk])).json()["results"]
        by_title = {r["title"]: r for r in got}
        assert set(by_title) == {"Mine", "Over"}
        assert by_title["Mine"]["join_url"] == "https://meet.example/a"
        assert by_title["Mine"]["status"] == "upcoming"
        assert by_title["Over"]["join_url"] is None and by_title["Over"]["status"] == "ended"
        assert client.get(reverse("live_api:session", args=[mine.pk])).status_code == 200
        theirs = LiveSession.objects.get(title="Theirs")
        assert client.get(reverse("live_api:session", args=[theirs.pk])).status_code == 404
        assert over.pk in {r["id"] for r in got}

    def test_status_boundaries(self, setup):
        now = timezone.now()
        s = session_for(setup, starts_at=now, ends_at=now + timedelta(hours=1))
        assert access.status(s, now - timedelta(seconds=1)) == "upcoming"
        assert access.status(s, now) == "in_progress"
        assert access.status(s, s.ends_at - timedelta(seconds=1)) == "in_progress"
        assert access.status(s, s.ends_at) == "ended"
        s.join_url = "https://x.example"
        assert access.join_open(s, s.ends_at - timedelta(seconds=1))
        assert not access.join_open(s, s.ends_at)


class TestManaging:
    def test_a_trainer_creates_and_becomes_the_trainer(self, setup, client):
        made = create(client, setup["trainer"], setup, trainer_id=setup["admin"].pk)
        assert made.status_code == 201, made.content
        s = LiveSession.objects.get()
        assert s.trainer == setup["trainer"]  # a non-admin can't name someone else
        assert AuditLog.objects.filter(action="live.session_created").count() == 1

    def test_an_admin_may_name_a_trainer_or_a_guest(self, setup, client):
        assert (
            create(client, setup["admin"], setup, trainer_id=setup["trainer"].pk).status_code == 201
        )
        assert LiveSession.objects.get().trainer == setup["trainer"]
        assert create(client, setup["admin"], setup, trainer_name="Guest Person").status_code == 201
        guest = LiveSession.objects.order_by("-pk").first()
        assert guest.trainer is None and guest.trainer_name == "Guest Person"

    def test_a_learner_or_someone_without_the_permission_cant(self, setup, client, make_role_user):
        assert create(client, setup["learner"], setup).status_code == 403
        mentor = make_role_user(Role.Name.MENTOR, username="m", email="m@e.com")
        assert create(client, mentor, setup).status_code == 403

    def test_another_trainers_session_is_not_found(self, setup, client, make_role_user):
        s = session_for(setup, trainer=setup["trainer"])
        other = make_role_user(Role.Name.TRAINER, username="t2", email="t2@e.com")
        client.force_login(other)
        url = reverse("console_api:live-session", args=[s.pk])
        assert client.get(url).status_code == 404
        assert client.patch(url, {"title": "x"}, content_type="application/json").status_code == 404

    def test_a_trainer_who_lost_the_permission_cant_edit(self, setup, client):
        s = session_for(setup, trainer=setup["trainer"])
        role = Role.objects.get(name=Role.Name.TRAINER)
        role.permissions.remove(*role.permissions.filter(codename="manage_sessions"))
        client.force_login(setup["trainer"])
        url = reverse("console_api:live-session", args=[s.pk])
        assert client.patch(url, {"title": "x"}, content_type="application/json").status_code == 403

    def test_only_an_admin_deletes_or_changes_the_trainer(self, setup, client):
        s = session_for(setup, trainer=setup["trainer"])
        client.force_login(setup["trainer"])
        url = reverse("console_api:live-session", args=[s.pk])
        assert client.delete(url).status_code == 403
        assert (
            client.patch(url, {"trainer_name": "Bob"}, content_type="application/json").status_code
            == 403
        )
        client.force_login(setup["admin"])
        assert client.delete(url).status_code == 204
        assert not LiveSession.objects.exists()

    @pytest.mark.parametrize(
        "body,message",
        [
            ({"starts_at": "2026-12-20T10:00:00"}, "time zone"),
            ({"starts_at": "soon"}, "date and time"),
            ({"ends_at": when(23)}, "end after it starts"),
            ({"join_url": "ftp://x.example"}, "http"),
            ({"join_url": "https://user:pw@x.example"}, "user name"),
            ({"join_url": "https://" + "x" * 2000 + ".example"}, "too long"),
            ({"title": "  "}, "title"),
            ({"group_ids": [999999]}, "doesn’t exist"),
            ({"group_ids": [1, 1]}, "twice"),
        ],
    )
    def test_checks(self, setup, client, body, message):
        got = create(client, setup["admin"], setup, **body)
        assert got.status_code == 400 and message in got.json()["detail"], got.json()

    def test_a_group_must_include_the_course(self, setup, client):
        stray = Program.objects.create(name="Stray")
        got = create(client, setup["admin"], setup, group_ids=[stray.pk])
        assert got.status_code == 400 and "doesn’t include this course" in got.json()["detail"]

    def test_the_module_is_kept_as_its_first_copy(self, setup, client):
        from apps.catalog import services as catalog

        newer = catalog.get_or_create_draft(setup["course"])
        copy = newer.root_node.children.order_by("order").first()
        assert create(client, setup["admin"], setup, module_id=copy.pk).status_code == 201
        assert LiveSession.objects.get().module_id == setup["mods"][0].pk

    def test_patch_refuses_groups(self, setup, client):
        s = session_for(setup)
        client.force_login(setup["admin"])
        got = client.patch(
            reverse("console_api:live-session", args=[s.pk]),
            {"group_ids": []},
            content_type="application/json",
        )
        assert got.status_code == 400 and "groups endpoint" in got.json()["detail"]

    def test_a_group_named_by_a_session_cant_be_deleted(self, setup):
        from django.db.models import ProtectedError

        session_for(setup, [setup["l1"]])
        with pytest.raises(ProtectedError):
            setup["l1"].delete()


class TestGroups:
    def put(self, client, s, ids, token=None):
        return client.put(
            reverse("console_api:live-session-groups", args=[s.pk]),
            {"group_ids": ids, "impact_token": token},
            content_type="application/json",
        )

    def test_preview_then_save(self, setup, client):
        s = session_for(setup)  # everyone
        SessionExclusion.objects.create(enrollment=setup["oth"], session=s)
        client.force_login(setup["admin"])
        preview = self.put(client, s, [setup["l1"].pk]).json()["preview"]
        assert preview["losing"] == []  # L2's one person has it switched off already
        assert [p["email"] for p in preview["kept_off"]] == ["oth@e.com"]
        assert preview["unaffected_count"] == 1
        saved = self.put(client, s, [setup["l1"].pk], preview["impact_token"])
        assert saved.status_code == 200 and saved.json()["saved"]
        assert set(s.group_links.values_list("program_id", flat=True)) == {setup["l1"].pk}
        assert SessionExclusion.objects.filter(session=s).count() == 1  # never touched
        assert AuditLog.objects.filter(action="live.session_changed").exists()

    def test_lists_who_loses_and_gains(self, setup, client):
        s = session_for(setup, [setup["l1"]])
        client.force_login(setup["admin"])
        preview = self.put(client, s, [setup["l2"].pk]).json()["preview"]
        assert [p["email"] for p in preview["losing"]] == ["lea@e.com"]
        assert [p["email"] for p in preview["gaining"]] == ["oth@e.com"]

    @pytest.mark.parametrize("meanwhile", ["enrolled", "withdrawn", "regrouped", "switched_off"])
    def test_a_change_meanwhile_is_caught(self, setup, client, make_role_user, meanwhile):
        s = session_for(setup)
        client.force_login(setup["admin"])
        token = self.put(client, s, [setup["l1"].pk]).json()["preview"]["impact_token"]
        if meanwhile == "enrolled":
            new = make_role_user(Role.Name.LEARNER, username="n", email="n@e.com")
            pin(new, setup["version"], program=setup["l2"])
        elif meanwhile == "withdrawn":
            Enrollment.objects.filter(pk=setup["oth"].pk).update(state="withdrawn")
        elif meanwhile == "regrouped":
            Enrollment.objects.filter(pk=setup["oth"].pk).update(program=setup["l1"])
        else:
            SessionExclusion.objects.create(enrollment=setup["oth"], session=s)
        got = self.put(client, s, [setup["l1"].pk], token)
        assert got.status_code == 409 and "preview" in got.json()
        assert not s.group_links.exists()

    def test_a_deleted_session_is_not_found(self, setup, client):
        s = session_for(setup)
        client.force_login(setup["admin"])
        token = self.put(client, s, [setup["l1"].pk]).json()["preview"]["impact_token"]
        LiveSession.objects.filter(pk=s.pk).delete()
        assert self.put(client, s, [setup["l1"].pk], token).status_code == 404

    def test_a_learner_group_change_preview_lists_sessions(self, setup):
        s = session_for(setup, [setup["l2"]], title="L2 only")
        off = session_for(setup, [setup["l2"]], title="Off for her")
        SessionExclusion.objects.create(enrollment=setup["lea"], session=off)
        preview = impact.change_group(setup["lea"], setup["l2"], None)["preview"]
        assert [x["title"] for x in preview["sessions"]["gaining"]] == ["L2 only"]
        assert [x["title"] for x in preview["sessions"]["kept_off"]] == ["Off for her"]
        assert s.pk


class TestSwitchOff:
    def test_get_and_set_for_one_person(self, setup, client):
        a, b = session_for(setup, title="A"), session_for(setup, [setup["l2"]], title="B")
        client.force_login(setup["admin"])
        url = reverse("console_api:enrollment-sessions", args=[setup["lea"].pk])
        rows = {r["title"]: r for r in client.get(url).json()["sessions"]}
        assert rows["A"]["available"] and not rows["B"]["in_group"]
        got = client.post(url, {"off_session_ids": [a.pk, b.pk]}, content_type="application/json")
        assert got.status_code == 200
        assert not access.can_see(setup["learner"], a)
        assert set(
            SessionExclusion.objects.filter(enrollment=setup["lea"]).values_list(
                "session_id", flat=True
            )
        ) == {a.pk, b.pk}
        client.post(url, {"off_session_ids": []}, content_type="application/json")
        assert access.can_see(setup["learner"], a)
        assert AuditLog.objects.filter(action="live.session_availability").count() == 2

    @pytest.mark.parametrize("bad", [[999999], "x", [1, 1]])
    def test_bad_ids(self, setup, client, bad):
        client.force_login(setup["admin"])
        url = reverse("console_api:enrollment-sessions", args=[setup["lea"].pk])
        assert (
            client.post(url, {"off_session_ids": bad}, content_type="application/json").status_code
            == 400
        )


class TestMaterials:
    def add(self, client, s, **body):
        return client.post(
            reverse("console_api:live-materials", args=[s.pk]),
            body,
            content_type="application/json",
        )

    def test_links_before_and_after_reorder_and_remove(self, setup, client):
        s = session_for(setup, trainer=setup["trainer"])
        client.force_login(setup["trainer"])
        for t in ("One", "Two", "Three"):
            assert (
                self.add(
                    client, s, when="before", kind="link", title=t, url="https://x.example"
                ).status_code
                == 201
            )
        ids = list(s.materials.order_by("order", "pk").values_list("pk", flat=True))
        swapped = [ids[2], ids[0], ids[1]]
        got = client.put(
            reverse("console_api:live-materials-order", args=[s.pk]),
            {"when": "before", "ids": swapped},
            content_type="application/json",
        )
        assert [m["id"] for m in got.json()["before"]] == swapped
        bad = client.put(
            reverse("console_api:live-materials-order", args=[s.pk]),
            {"when": "before", "ids": swapped[:2]},
            content_type="application/json",
        )
        assert bad.status_code == 409
        gone = client.delete(reverse("console_api:live-material", args=[s.pk, ids[0]]))
        assert [m["id"] for m in gone.json()["before"]] == [ids[2], ids[1]]

    def test_a_foreign_material_id_is_not_found(self, setup, client):
        s, other = session_for(setup), session_for(setup)
        m = SessionMaterial.objects.create(
            session=other, when="before", kind="link", title="x", url="https://x.example"
        )
        client.force_login(setup["admin"])
        assert (
            client.delete(reverse("console_api:live-material", args=[s.pk, m.pk])).status_code
            == 404
        )

    def test_attach_a_ready_video_they_uploaded(self, setup, client):
        s = session_for(setup, trainer=setup["trainer"])
        mine = MediaAsset.objects.create(
            uploaded_by=setup["trainer"], original_name="a.mp4", size_bytes=1, status="ready"
        )
        theirs = MediaAsset.objects.create(
            uploaded_by=setup["admin"], original_name="b.mp4", size_bytes=1, status="ready"
        )
        waiting = MediaAsset.objects.create(
            uploaded_by=setup["trainer"], original_name="c.mp4", size_bytes=1
        )
        client.force_login(setup["trainer"])
        assert (
            self.add(
                client, s, when="after", kind="video", title="R", media_asset=mine.pk
            ).status_code
            == 201
        )
        assert (
            self.add(
                client, s, when="after", kind="video", title="R", media_asset=theirs.pk
            ).status_code
            == 404
        )
        assert (
            self.add(
                client, s, when="after", kind="video", title="R", media_asset=waiting.pk
            ).status_code
            == 400
        )
        assert (
            self.add(
                client, s, when="before", kind="video", title="R", media_asset=mine.pk
            ).status_code
            == 400
        )

    def test_learners_see_ready_recordings_only_and_may_stream_them(self, setup, client):
        s = session_for(setup, [setup["l1"]])
        ready = MediaAsset.objects.create(
            uploaded_by=setup["admin"], original_name="a.mp4", size_bytes=1, status="ready"
        )
        waiting = MediaAsset.objects.create(
            uploaded_by=setup["admin"], original_name="b.mp4", size_bytes=1
        )
        for a in (ready, waiting):
            SessionMaterial.objects.create(
                session=s, when="after", kind="video", title=a.original_name, media_asset=a
            )
        client.force_login(setup["learner"])
        got = client.get(reverse("live_api:session", args=[s.pk])).json()
        assert [m["title"] for m in got["after"]] == ["a.mp4"]
        from apps.media_pipeline import access as media_access

        assert media_access.can_view(setup["learner"], ready).allowed
        assert not media_access.can_view(setup["other"], ready).allowed  # L2: not theirs
        SessionExclusion.objects.create(enrollment=setup["lea"], session=s)
        assert not media_access.can_view(setup["learner"], ready).allowed

    def test_deleting_the_session_keeps_the_video(self, setup, client):
        s = session_for(setup)
        a = MediaAsset.objects.create(
            uploaded_by=setup["admin"], original_name="a.mp4", size_bytes=1, status="ready"
        )
        SessionMaterial.objects.create(
            session=s, when="after", kind="video", title="R", media_asset=a
        )
        client.force_login(setup["admin"])
        assert client.delete(reverse("console_api:live-session", args=[s.pk])).status_code == 204
        assert MediaAsset.objects.filter(pk=a.pk).exists()


class TestRecordingUpload:
    @pytest.fixture(autouse=True)
    def _isolated(self, media_dirs, monkeypatch):
        from apps.media_pipeline import services as media

        self.queued = []
        monkeypatch.setattr(media, "enqueue", lambda pk, **kw: self.queued.append(pk) or True)

    def upload(self, client, s, content, name="rec.mp4"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return client.post(
            reverse("console_api:live-recordings", args=[s.pk]),
            {"file": SimpleUploadedFile(name, content, content_type="video/mp4"), "title": "Day 1"},
        )

    def test_a_real_video_is_stored_and_listed(
        self, setup, client, sample_clip, django_capture_on_commit_callbacks
    ):
        s = session_for(setup, trainer=setup["trainer"])
        client.force_login(setup["trainer"])
        with django_capture_on_commit_callbacks(execute=True):
            got = self.upload(client, s, sample_clip.read_bytes())
        assert got.status_code == 201, got.content
        after = got.json()["after"]
        assert after[0]["title"] == "Day 1" and after[0]["status"] == "uploaded"
        assert self.queued == [after[0]["media_asset"]]

    def test_someone_elses_session_stores_nothing(self, setup, client, media_dirs, make_role_user):
        s = session_for(setup, trainer=setup["trainer"])
        other = make_role_user(Role.Name.TRAINER, username="t3", email="t3@e.com")
        client.force_login(other)
        assert self.upload(client, s, b"not read").status_code == 404
        assert not MediaAsset.objects.exists()

    def test_a_failure_after_storing_removes_the_file(
        self, setup, client, sample_clip, media_dirs, monkeypatch
    ):
        from apps.live import services

        s = session_for(setup, trainer=setup["trainer"])
        real = SessionMaterial.objects.create

        def boom(**kw):
            if kw.get("kind") == "video":
                raise RuntimeError("insert failed")
            return real(**kw)

        monkeypatch.setattr(services.SessionMaterial.objects, "create", boom)
        client.force_login(setup["trainer"])
        client.raise_request_exception = False
        assert self.upload(client, s, sample_clip.read_bytes()).status_code == 500
        assert not MediaAsset.objects.exists()
        originals = media_dirs / "originals"
        assert not originals.exists() or not any(originals.iterdir())
