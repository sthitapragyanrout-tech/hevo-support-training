"""Write every session link to a quiz or mentor-rated activity as JSON, to keep them across a
rollback of `live 0003` (whose backward step deletes them). Read-only.

    manage.py dump_session_links > session_links.json

Bring them back after `live 0003` is applied again with `restore_session_links`.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.live.models import SessionMaterial

FORMAT = "session-links/1"


class Command(BaseCommand):
    help = "Print every session activity link as JSON (read-only)."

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
        self.stdout.write(json.dumps({"format": FORMAT, "links": links}, indent=2))
        self.stderr.write(f"{len(links)} session activity link(s) written.")
