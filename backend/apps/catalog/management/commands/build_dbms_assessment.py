"""
Add the DBMS intern assessment to a course's **draft**: two modules, "DBMS Assessment: Set A" and
"DBMS Assessment: Set B", each with one lesson holding one 15-question quiz worth 30 marks
(exam mode on, one attempt). The questions are in `_dbms_assessment_data.py`.

    manage.py build_dbms_assessment --course "Intern Training 2026" --dry-run
    manage.py build_dbms_assessment --course "Intern Training 2026" --pass-mark 60
    manage.py build_dbms_assessment --course "Intern Training 2026" \
        --opens-at 2026-12-12T10:00+05:30 --closes-at 2026-12-12T11:30+05:30 --time-limit 60

The schedule arguments are optional and simply set the quizzes' own schedule settings (the same
ones Studio edits); they can be set or changed in Studio afterwards instead.

`--course` takes the course's slug or its exact title. The modules go at the end of the course.
If the course has no draft, one is started from the latest published version (as Studio's "Edit"
does). It goes through the same services Studio uses, never publishes and never enrols anyone:
review the draft in Studio, then publish. Running it again on a draft that already has these
modules is refused, so nothing is added twice.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.activities import quiz
from apps.activities.registry import validate_config
from apps.catalog import services
from apps.catalog.models import ContentNode, Course

from ._dbms_assessment_data import SETS


def module_title(key: str) -> str:
    return f"DBMS Assessment: Set {key}"


def quiz_config(questions: list[dict], pass_mark: int, schedule: dict | None = None) -> dict:
    return {
        "questions": questions,
        "pass_threshold": pass_mark / 100,
        "exam_mode": True,
        **(schedule or {}),
    }


class _DryRun(Exception):
    """Raised to roll the transaction back after a dry run has said what it would do."""


class Command(BaseCommand):
    help = "Add the DBMS assessment (Set A and Set B quizzes) to a course's draft."

    def add_arguments(self, parser):
        parser.add_argument("--course", required=True, help="The course's slug or exact title.")
        parser.add_argument(
            "--pass-mark",
            type=int,
            default=60,
            help="Pass mark as a percentage of the 30 marks (default 60).",
        )
        parser.add_argument(
            "--opens-at", help="When the quizzes open: an ISO date-time with a time zone."
        )
        parser.add_argument(
            "--closes-at", help="When they close: an ISO date-time with a time zone."
        )
        parser.add_argument("--time-limit", type=int, help="Minutes per attempt (1 to 600).")
        parser.add_argument(
            "--dry-run", action="store_true", help="Check everything and say what would be added."
        )

    def handle(self, *args, **options):
        pass_mark = options["pass_mark"]
        if not 0 <= pass_mark <= 100:
            raise CommandError("--pass-mark is a percentage from 0 to 100.")
        course = self._course(options["course"])
        schedule = {
            key: value
            for key, value in (
                ("opens_at", options.get("opens_at")),
                ("closes_at", options.get("closes_at")),
                ("time_limit_minutes", options.get("time_limit")),
            )
            if value is not None
        }

        # Check the content before touching anything: a mistake in the data stops here. (Not the
        # strict check: that also wants a Mentor to exist, which publishing checks, not drafting.)
        for key, questions in SETS.items():
            config = quiz_config(questions, pass_mark, schedule)
            problems = validate_config("mcq", config, strict=False)
            problems += quiz._schedule_problems(config)
            if problems:
                raise CommandError(f"Set {key} isn't a valid quiz: {problems[0]}")

        try:
            with transaction.atomic():
                self._build(course, pass_mark, schedule, dry=options["dry_run"])
        except _DryRun:
            self.stdout.write("Dry run: nothing was changed.")
        except (services.NotEditable, services.InvalidOperation) as exc:
            raise CommandError(str(exc)) from exc

    def _course(self, ref: str) -> Course:
        live = Course.objects.filter(archived_at__isnull=True)
        by_slug = live.filter(slug=ref).first()
        if by_slug is not None:
            return by_slug
        # The title is versioned content (the newest version's root), not a column.
        wanted = ref.strip().casefold()
        found = [c for c in live if c.title.strip().casefold() == wanted]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise CommandError(f"More than one course is called “{ref}”. Use its slug.")
        raise CommandError(f"No course with the slug or title “{ref}”.")

    def _build(self, course: Course, pass_mark: int, schedule: dict, *, dry: bool) -> None:
        had_draft = services.open_version(course) is not None
        version = services.get_or_create_draft(course)
        services.assert_editable(version)
        root = version.root_node
        if root is None:
            raise CommandError("This course's draft has no content tree to add to.")
        existing = set(
            ContentNode.objects.filter(
                course_version=version, kind=ContentNode.Kind.SEGMENT
            ).values_list("title", flat=True)
        )
        clash = [module_title(k) for k in SETS if module_title(k) in existing]
        if clash:
            raise CommandError(
                f"The draft already has {', '.join(clash)}. Nothing was added; remove or rename "
                "those modules in Studio first if you want to rebuild them."
            )

        self.stdout.write(
            f"{course.title}: {'using the existing' if had_draft else 'started a new'} draft "
            f"(version {version.version})."
        )
        for key, questions in SETS.items():
            module = services.add_node(root, title=module_title(key))
            lesson = services.add_node(module, title=f"DBMS Assessment (Set {key})")
            config = quiz_config(questions, pass_mark, schedule)
            services.add_activity(
                lesson,
                activity_type="mcq",
                title=f"DBMS Assessment, Set {key}",
                config=config,
                max_attempts=1,
                is_required=True,
            )
            written = [q for q in questions if quiz.is_written(q)]
            self.stdout.write(
                f"  Added “{module.title}”: {len(questions)} questions "
                f"({len(questions) - len(written)} choice, {len(written)} written), "
                f"{quiz.total_points(config)} marks, pass mark {pass_mark}%, exam mode on, "
                "1 attempt"
                + (f", schedule {quiz.schedule(config).payload()}" if schedule else "")
                + "."
            )
        if dry:
            raise _DryRun
        self.stdout.write(
            "Done. Nothing is published and nobody is enrolled. Review the draft in Studio, then "
            "publish it. When enrolling, tick only the set each intern should take."
        )
