"""Bring back session activity links, and the descriptions on external links, from a
`dump_session_links` file, after `live 0003` has been applied again. Safe to run more than once:
a link that is already there is left alone, and a description is only put back on a link that
has none (one typed since is never overwritten).

    manage.py restore_session_links session_links.json

A link whose session or activity no longer exists (or no longer qualifies) is skipped and listed.
Each restored link gets an audit row; all of one run share a batch id. One transaction: if
anything fails, nothing is restored.
"""

from __future__ import annotations

import json
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.audit import services as audit
from apps.enrollment import locks as enrollment_locks
from apps.live import locks
from apps.live.errors import LiveError
from apps.live.models import LiveSession, SessionMaterial
from apps.live.services import first_copy_on

from .dump_session_links import FORMATS


class Command(BaseCommand):
    help = "Restore session activity links from a dump_session_links file."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, path: str, **options):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            raise CommandError(f"Can't read {path}: {exc}") from exc
        if not isinstance(data, dict) or data.get("format") not in FORMATS:
            raise CommandError("That isn't a dump_session_links file.")
        links = data.get("links") or []
        descriptions = data.get("descriptions") or []
        restored, already, skipped = 0, 0, []
        described, described_already = 0, 0
        batch = uuid.uuid4().hex
        with transaction.atomic():
            sessions = {
                s.pk: s
                for s in LiveSession.objects.filter(
                    pk__in={
                        x.get("session")
                        for x in [*links, *descriptions]
                        if isinstance(x.get("session"), int)
                    }
                )
            }
            # The usual order: the courses, then the sessions (as Studio's delete takes them).
            enrollment_locks.courses(s.course_id for s in sessions.values())
            locks.sessions(sessions)
            for x in links:
                session = sessions.get(x.get("session"))
                label = f"session {x.get('session')} · {x.get('title')!r}"
                if session is None:
                    skipped.append(f"{label}: the session no longer exists")
                    continue
                try:
                    activity = first_copy_on(session.course_id, x.get("activity"))
                except LiveError as exc:
                    skipped.append(f"{label}: {exc.args[0]}")
                    continue
                if SessionMaterial.objects.filter(session=session, activity=activity).exists():
                    already += 1
                    continue
                m = SessionMaterial.objects.create(
                    session=session,
                    when=SessionMaterial.When.AFTER,
                    kind=SessionMaterial.Kind.ACTIVITY,
                    title=str(x.get("title") or activity.title)[:200],
                    description=str(x.get("description") or "")[:500],
                    activity=activity,
                    order=x.get("order") if isinstance(x.get("order"), int) else 0,
                )
                audit.record(
                    None,
                    "live.material_restored",
                    target_type="live_session",
                    target_id=session.pk,
                    target_label=session.title,
                    changes={
                        "material": m.pk,
                        "activity": activity.pk,
                        "title": m.title,
                        "batch": batch,
                    },
                )
                restored += 1
            for x in descriptions:
                label = f"session {x.get('session')} · link {x.get('title')!r}"
                text = str(x.get("description") or "")[:500]
                # The same link: same row, session and address (ids may have been reused).
                material = x.get("material")
                link = SessionMaterial.objects.filter(
                    pk=material if isinstance(material, int) else 0,
                    session_id=x.get("session"),
                    kind=SessionMaterial.Kind.LINK,
                    url=x.get("url") or "",
                ).first()
                if link is None or link.session_id not in sessions:
                    skipped.append(f"{label}: the link no longer exists")
                    continue
                if link.description == text:
                    described_already += 1
                    continue
                if link.description:
                    skipped.append(f"{label}: it has a different description now (kept)")
                    continue
                link.description = text
                link.save(update_fields=["description"])
                audit.record(
                    None,
                    "live.material_restored",
                    target_type="live_session",
                    target_id=link.session_id,
                    target_label=sessions[link.session_id].title,
                    changes={"material": link.pk, "description": text, "batch": batch},
                )
                described += 1
        self.stdout.write(f"Restored {restored}; already there {already}; skipped {len(skipped)}.")
        if descriptions:
            self.stdout.write(
                f"Link descriptions: restored {described}; already there {described_already}."
            )
        for line in skipped:
            self.stdout.write(f"  skipped: {line}")
