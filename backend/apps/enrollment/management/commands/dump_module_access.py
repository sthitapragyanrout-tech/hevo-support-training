"""Print every group setting and every intern's own setting (modules and lessons) as JSON.

Run before rolling back `enrollment 0005`: rolling back keeps everyone's modules as they are, but
drops *why* (these settings). `kind` says which are lessons. Keep the output to enter them again
later."""

import json

from django.core.management.base import BaseCommand

from apps.enrollment.models import GroupModuleSetting, ModuleOverride


class Command(BaseCommand):
    help = "Print group module settings and interns' own module settings as JSON."

    def handle(self, *args, **options):
        data = {
            "group_settings": [
                {
                    "group": s.program.name,
                    "group_id": s.program_id,
                    "module": s.module.title,
                    "kind": s.module.kind,
                    "module_id": s.module_id,
                    "available": s.available,
                }
                for s in GroupModuleSetting.objects.select_related("program", "module")
            ],
            "own_settings": [
                {
                    "enrollment_id": o.enrollment_id,
                    "user": o.enrollment.user.email,
                    "course": o.enrollment.course.title,
                    "module": o.module.title,
                    "kind": o.module.kind,
                    "module_id": o.module_id,
                    "available": o.available,
                }
                for o in ModuleOverride.objects.select_related(
                    "enrollment__user", "enrollment__course", "module"
                )
            ],
        }
        self.stdout.write(json.dumps(data, indent=2))
