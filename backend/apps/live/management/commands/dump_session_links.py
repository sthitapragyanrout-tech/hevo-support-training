"""Write what a rollback of `live 0003` would lose as JSON, to keep it across that rollback.
Read-only. Its backward step deletes every session link to a quiz or mentor-rated activity, and
drops the `description` column, so the descriptions on external links go too: both are written.

    manage.py dump_session_links > session_links.json

Bring them back after `live 0003` is applied again with `restore_session_links`.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.live.models import SessionMaterial

FORMAT = "session-links/2"
#: Files from before external-link descriptions were kept: still restorable.
FORMATS = {"session-links/1", FORMAT}


class Command(BaseCommand):
    help = "Print every session activity link and link description as JSON (read-only)."

    def handle(self, *args, **options):
        rows = (
            SessionMaterial.objects.filter(kind=SessionMaterial.Kind.ACTIVITY)
            .select_related("session", "activity")
            .order_by("session_id", "order", "pk")
        )
        links = [
            {
                "session": m.session_id,
                "session_title": m.session.title,
                "when": m.when,
                "order": m.order,
                "title": m.title,
                "description": m.description,
                "activity": m.activity_id,  # its first copy
                "activity_title": m.activity.title if m.activity else None,
            }
            for m in rows
        ]
        described = (
            SessionMaterial.objects.filter(kind=SessionMaterial.Kind.LINK)
            .exclude(description="")
            .order_by("session_id", "pk")
        )
        descriptions = [
            {
                "material": m.pk,
                "session": m.session_id,
                "url": m.url,
                "title": m.title,
                "description": m.description,
            }
            for m in described
        ]
        self.stdout.write(
            json.dumps({"format": FORMAT, "links": links, "descriptions": descriptions}, indent=2)
        )
        self.stderr.write(
            f"{len(links)} session activity link(s) and {len(descriptions)} link "
            "description(s) written."
        )
