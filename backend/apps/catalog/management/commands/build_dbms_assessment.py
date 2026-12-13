"""
Add the DBMS intern assessment to a course's **draft**: one module per set, "DBMS Assessment:
Set A" and so on, each with one lesson, "DBMS Assessment (Set A)", holding one 15-question quiz
worth 30 marks (exam mode on, one attempt). The questions are in `_dbms_assessment_data.py`.
`--sets` picks the sets (default A and B, the original pair); Set C is added on its own later.

    manage.py build_dbms_assessment --course "Intern Training 2026" --dry-run
    manage.py build_dbms_assessment --course "Intern Training 2026" --pass-mark 60
    manage.py build_dbms_assessment --course "Intern Training 2026" \
        --opens-at 2026-12-12T10:00+05:30 --closes-at 2026-12-12T11:30+05:30 --time-limit 60
    manage.py build_dbms_assessment --course "Intern Training 2026" --sets C --after-module 4

`--after-module` takes a module's exact title or its position (4 = the fourth module), and puts
the new modules right after it; without it they go at the end of the course.

The schedule arguments are optional and simply set the quizzes' own schedule settings (the same
ones Studio edits); they can be set or changed in Studio afterwards instead.

`--course` takes the course's slug or its exact title. If the course has no draft, one is
started from the latest published version (as Studio's "Edit" does). It goes through the same
services Studio uses, never publishes and never enrols anyone: review the draft in Studio, then
publish. Running it again on a draft that already has these modules is refused, so nothing is
added twice.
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


def find_module(version, ref: str) -> ContentNode:
    """A module of `version` by its exact title (any case) or its 1-based position."""
    modules = list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT).order_by(
            "order", "id"
        )
    )
    wanted = ref.strip()
    if wanted.isdigit():
        position = int(wanted)
        if 1 <= position <= len(modules):
            return modules[position - 1]
        raise CommandError(
            f"The draft has {len(modules)} modules, so there's no module {position}."
        )
    found = [m for m in modules if m.title.strip().casefold() == wanted.casefold()]
    if len(found) == 1:
        return found[0]
    names = ", ".join(f"{i}. {m.title}" for i, m in enumerate(modules, start=1))
    if found:
        raise CommandError(f"More than one module is called “{ref}”. Use its number: {names}.")
    raise CommandError(f"No module called “{ref}”. The modules are: {names}.")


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
    help = "Add DBMS assessment quizzes (Set A, B or C) to a course's draft."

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
            "--sets", default="A,B", help="Which sets to add, comma-separated (default A,B)."
        )
        parser.add_argument(
            "--after-module",
            help="Put the new modules after this module: its exact title or its number.",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Check everything and say what would be added."
        )

    def handle(self, *args, **options):
        pass_mark = options["pass_mark"]
        if not 0 <= pass_mark <= 100:
            raise CommandError("--pass-mark is a percentage from 0 to 100.")
        keys = [k.strip().upper() for k in options["sets"].split(",") if k.strip()]
        unknown = [k for k in keys if k not in SETS]
        if not keys or unknown or len(set(keys)) != len(keys):
            raise CommandError(f"--sets takes some of {', '.join(SETS)}, each once.")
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
        for key in keys:
            config = quiz_config(SETS[key], pass_mark, schedule)
            problems = validate_config("mcq", config, strict=False)
            problems += quiz.schedule_problems(config)
            if problems:
                raise CommandError(f"Set {key} isn't a valid quiz: {problems[0]}")

        try:
            with transaction.atomic():
                self._build(
                    course,
                    keys,
                    pass_mark,
                    schedule,
                    after_module=options.get("after_module"),
                    dry=options["dry_run"],
                )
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

    def _build(
        self,
        course: Course,
        keys: list[str],
        pass_mark: int,
        schedule: dict,
        *,
        after_module: str | None,
        dry: bool,
    ) -> None:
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
        clash = [module_title(k) for k in keys if module_title(k) in existing]
        if clash:
            raise CommandError(
                f"The draft already has {', '.join(clash)}. Nothing was added; remove or rename "
                "those modules in Studio first if you want to rebuild them."
            )

        self.stdout.write(
            f"{course.title}: {'using the existing' if had_draft else 'started a new'} draft "
            f"(version {version.version})."
        )
        anchor = find_module(version, after_module) if after_module else None
        if anchor is not None:
            self.stdout.write(f"  Adding after “{anchor.title}”.")
        for key in keys:
            questions = SETS[key]
            if anchor is None:
                module = services.add_node(root, title=module_title(key))
            else:
                module = services.add_node(root, title=module_title(key), after=anchor.pk)
                anchor = module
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
