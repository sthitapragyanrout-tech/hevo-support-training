"""
Add a knowledge-check quiz to an existing lesson in a course's **draft**. The questions are in
`_knowledge_check_data.py`; `--check` picks one (default `week-1`, 10 choice questions).

    manage.py add_knowledge_check --course "Intern Training 2026" \\
        --lesson "Knowledge Check - 01" --dry-run
    manage.py add_knowledge_check --course "Intern Training 2026" \\
        --module 1 --lesson "Knowledge Check - 01"

`--lesson` is the lesson's exact title (any case). `--module` (its exact title or its number,
1 = the first module) is only needed when more than one lesson has that title. The quiz is marked
automatically, exam mode is off, and interns may retake it as often as they like unless
`--attempts` says otherwise.

Like `build_dbms_assessment`, it uses the same services Studio uses, never publishes and never
enrols anyone: review the draft in Studio, then publish. Running it again on a lesson that
already has this quiz is refused.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.activities import quiz
from apps.activities.registry import validate_config
from apps.catalog import services
from apps.catalog.models import Activity, ContentNode

from ._knowledge_check_data import CHECKS
from .build_dbms_assessment import Command as BuildCommand
from .build_dbms_assessment import find_module


class _DryRun(Exception):
    """Raised to roll the transaction back after a dry run has said what it would do."""


class Command(BaseCommand):
    help = "Add a knowledge-check quiz to an existing lesson in a course's draft."

    def add_arguments(self, parser):
        parser.add_argument("--course", required=True, help="The course's slug or exact title.")
        parser.add_argument("--lesson", required=True, help="The lesson's exact title.")
        parser.add_argument(
            "--module", help="The lesson's module (exact title or number), if the title repeats."
        )
        parser.add_argument(
            "--check", default="week-1", help=f"Which quiz: {', '.join(CHECKS)} (default week-1)."
        )
        parser.add_argument(
            "--pass-mark", type=int, default=60, help="Pass mark as a percentage (default 60)."
        )
        parser.add_argument(
            "--attempts", type=int, default=0, help="Attempts allowed (default 0 = unlimited)."
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Check everything and say what would be added."
        )

    def handle(self, *args, **options):
        if options["check"] not in CHECKS:
            raise CommandError(f"--check is one of: {', '.join(CHECKS)}.")
        title, questions = CHECKS[options["check"]]
        pass_mark = options["pass_mark"]
        if not 0 <= pass_mark <= 100:
            raise CommandError("--pass-mark is a percentage from 0 to 100.")
        if options["attempts"] < 0:
            raise CommandError("--attempts is 0 (unlimited) or more.")
        config = {"questions": questions, "pass_threshold": pass_mark / 100}
        problems = validate_config("mcq", config, strict=False)
        if problems:
            raise CommandError(f"“{title}” isn't a valid quiz: {problems[0]}")

        course = BuildCommand()._course(options["course"])
        try:
            with transaction.atomic():
                had_draft = services.open_version(course) is not None
                version = services.get_or_create_draft(course)
                services.assert_editable(version)
                lesson = self._lesson(version, options["lesson"], options.get("module"))
                if Activity.objects.filter(
                    content_node=lesson, activity_type="mcq", title=title
                ).exists():
                    raise CommandError(
                        f"“{lesson.title}” already has “{title}”. Nothing was added; remove it in "
                        "Studio first if you want to rebuild it."
                    )
                self.stdout.write(
                    f"{course.title}: {'using the existing' if had_draft else 'started a new'} "
                    f"draft (version {version.version})."
                )
                services.add_activity(
                    lesson,
                    activity_type="mcq",
                    title=title,
                    config=config,
                    max_attempts=options["attempts"],
                    is_required=True,
                )
                attempts = options["attempts"] or "unlimited"
                module = lesson.parent.title if lesson.parent else ""
                self.stdout.write(
                    f"  Added “{title}” to “{module}” › “{lesson.title}”: "
                    f"{len(questions)} questions, {quiz.total_points(config)} marks, pass mark "
                    f"{pass_mark}%, exam mode off, {attempts} attempts."
                )
                if options["dry_run"]:
                    raise _DryRun
        except _DryRun:
            self.stdout.write("Dry run: nothing was changed.")
            return
        except (services.NotEditable, services.InvalidOperation) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            "Done. Nothing is published. Review the draft in Studio, then publish it."
        )

    def _lesson(self, version, title: str, module_ref: str | None) -> ContentNode:
        lessons = ContentNode.objects.filter(
            course_version=version, kind=ContentNode.Kind.TOPIC
        ).select_related("parent")
        if module_ref:
            lessons = lessons.filter(parent=find_module(version, module_ref))
        wanted = title.strip().casefold()
        found = [n for n in lessons if n.title.strip().casefold() == wanted]
        if len(found) == 1:
            return found[0]
        if found:
            where = ", ".join(f"“{n.parent.title if n.parent else ''}”" for n in found)
            raise CommandError(
                f"More than one lesson is called “{title}” (in {where}). Add --module."
            )
        raise CommandError(
            f"No lesson called “{title}”"
            + (" in that module." if module_ref else " in the draft.")
            + " Check the exact title in Studio."
        )
