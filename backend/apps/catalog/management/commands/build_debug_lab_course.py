"""
Create the **Debug Lab** course: its own course (its own card on My courses, next to the others),
as a draft. Interns open everything from here, already signed in to Debug Lab.

    manage.py build_debug_lab_course --dry-run
    manage.py build_debug_lab_course
    manage.py build_debug_lab_course --sources mysql,postgres,mongodb --in-order

What it adds:

* Module "Start here": readings that open Debug Lab's handbook (`?page=guide`), the destination
  set-up page (`?page=destination`), the helper page (`?page=helper`) and the logs chapter
  (`?page=logs`), each through this
  tool's launch link, so the intern arrives signed in.
* Module "Level 1: Debug with logs and docs" (Debug Lab's Part A): a lesson per source
  (MySQL, PostgreSQL...), each holding that source's Debug Lab activity. Then module
  "Level 2: Debug with internal tools" (Part B), the same; sources that only have Part A are
  left out of it. An activity completes when Debug Lab reports
  that every incident switched on for that source and part is submitted.

`--sources` picks the sources (default: all of them, in Debug Lab's order). `--in-order` makes
learners go lesson by lesson (Studio can change it later). It uses the same services Studio uses,
never publishes and never enrols anyone: review the draft in Studio, then publish and enrol.
Running it again while a course with this title exists is refused, so nothing is made twice.
`--replace` archives the existing "Debug Lab" course first, but only while nobody is enrolled in
it (an unused draft, say); archiving keeps it, hidden, and Studio can restore it.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse

from apps.activities.debug_lab import PART_A_ONLY, PARTS, SOURCES
from apps.catalog import services
from apps.catalog.models import Course, CourseVersion
from apps.enrollment.models import Enrollment

TITLE = "Debug Lab"
DESCRIPTION = (
    "Build real Hevo pipelines on practice databases, then investigate the incidents that break "
    "them: find the cause in the docs, logs and internal tools, fix it, and write it up the way "
    "you would for a customer. Trainers grade each write-up."
)

# (lesson title, Debug Lab page, minutes, what it is for)
START_HERE = [
    ("Read the Debug Lab handbook", "guide", 15, "How the lab works and the rules for each level."),
    (
        "Set up your destination",
        "destination",
        10,
        "Create the destination your pipelines load into before you build one.",
    ),
    (
        "Connect the Debug Lab helper",
        "helper",
        10,
        "Connect Pritunl and keep the helper running while you work in the lab.",
    ),
    (
        "Logs and how Hevo works",
        "logs",
        120,
        "How MySQL, PostgreSQL, MongoDB and Snowflake record changes and how Hevo reads "
        "them, with hands-on steps on your own sandbox. Read it before Level 1.",
    ),
]


# How many incidents Debug Lab has for each source and part (its incident sheet). Only used to
# show learners a realistic time per lesson; keep in step when Debug Lab adds incidents.
INCIDENTS: dict[tuple[str, str], int] = {
    ("mysql", "A"): 12,
    ("mysql", "B"): 4,
    ("postgres", "A"): 12,
    ("postgres", "B"): 4,
    ("mssql", "A"): 4,
    ("mssql", "B"): 1,
    ("mongodb", "A"): 3,
    ("mongodb", "B"): 2,
    ("rest_api", "A"): 6,
    ("rest_api", "B"): 2,
    ("gsheets", "A"): 3,
    ("gdrive", "A"): 2,
    ("s3", "A"): 5,
    ("platform", "A"): 3,
    ("platform", "B"): 1,
}


def part_lesson_title(part: str) -> str:
    return PARTS[part]


class _DryRun(Exception):
    """Raised to roll the transaction back after a dry run has said what it would do."""


class Command(BaseCommand):
    help = "Create the Debug Lab course (its own course card) as a draft."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sources",
            default=",".join(SOURCES),
            help=f"Sources to add, comma-separated (default all: {', '.join(SOURCES)}).",
        )
        parser.add_argument(
            "--owner", help="Email of the person shown as the course's creator (optional)."
        )
        parser.add_argument(
            "--in-order", action="store_true", help="Learners go through lessons in order."
        )
        parser.add_argument(
            "--minutes-per-incident",
            type=int,
            default=90,
            help="Time shown per incident, in minutes (default 90: incidents take 1 to 2 hours).",
        )
        parser.add_argument(
            "--replace",
            action="store_true",
            help="Archive the existing Debug Lab course first (only if nobody is enrolled).",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Check everything and say what would be added."
        )

    def handle(self, *args, **options):
        keys = [k.strip() for k in options["sources"].split(",") if k.strip()]
        unknown = [k for k in keys if k not in SOURCES]
        if not keys or unknown or len(set(keys)) != len(keys):
            raise CommandError(f"--sources takes some of {', '.join(SOURCES)}, each once.")
        owner = None
        if options.get("owner"):
            owner = get_user_model().objects.filter(email__iexact=options["owner"]).first()
            if owner is None:
                raise CommandError(f"No user with the email “{options['owner']}”.")
        live = Course.objects.filter(archived_at__isnull=True)
        existing = [c for c in live if c.title.strip().casefold() == TITLE.casefold()]
        if existing and not options["replace"]:
            raise CommandError(
                f"A course called “{TITLE}” already exists. Nothing was added; edit it in Studio, "
                "or run again with --replace to archive it and build a fresh one."
            )
        enrolled = [c for c in existing if Enrollment.objects.filter(course=c).exists()]
        if enrolled:
            raise CommandError(
                f"People are enrolled in the existing “{TITLE}” course, so it wasn't replaced. "
                "Change it in Studio instead."
            )
        try:
            with transaction.atomic():
                for old in existing:
                    services.archive_course(old)
                    self.stdout.write(
                        f"Archived the existing “{TITLE}” course (slug “{old.slug}”)."
                    )
                self._build(
                    keys,
                    owner,
                    in_order=options["in_order"],
                    dry=options["dry_run"],
                    per_incident=max(1, options["minutes_per_incident"]),
                )
        except _DryRun:
            self.stdout.write("Dry run: nothing was changed.")
        except (services.NotEditable, services.InvalidOperation) as exc:
            raise CommandError(str(exc)) from exc

    def _build(
        self, keys: list[str], owner, *, in_order: bool, dry: bool, per_incident: int = 90
    ) -> None:
        course = services.create_course(title=TITLE, description=DESCRIPTION, user=owner)
        version = services.get_or_create_draft(course)
        root = version.root_node
        if root is None:  # pragma: no cover - create_course always sets it
            raise CommandError("The new course has no content tree.")
        launch = reverse("debug_lab:launch")
        self.stdout.write(f"Created “{TITLE}” (draft, version {version.version}).")

        start = services.add_node(root, title="Start here", description="Do these first.")
        for title, page, minutes, why in START_HERE:
            lesson = services.add_node(
                start, title=title, description=why, estimated_minutes=minutes
            )
            services.add_activity(
                lesson,
                activity_type="reading",
                title=title,
                config={"source_url": f"{launch}?page={page}", "estimated_read_minutes": minutes},
            )
        self.stdout.write(f"  Added “Start here”: {len(START_HERE)} readings.")

        activities = 0
        for part in PARTS:
            keys_here = [k for k in keys if part == "A" or k not in PART_A_ONLY]
            if not keys_here:
                continue
            module = services.add_node(
                root,
                title=part_lesson_title(part),
                description=(
                    "Find the cause in the docs and logs, the way a customer would see it."
                    if part == "A"
                    else "Use Hevo's internal tools to find and confirm the cause."
                ),
            )
            for key in keys_here:
                name = SOURCES[key]
                count = INCIDENTS.get((key, part), 1)
                lesson = services.add_node(
                    module,
                    title=name,
                    description=(
                        f"Build a {name} pipeline in Debug Lab and solve its "
                        f"{count} incident{'s' if count != 1 else ''}."
                    ),
                    estimated_minutes=count * per_incident,
                )
                services.add_activity(
                    lesson,
                    activity_type="debug_lab",
                    title=f"{name}, {part_lesson_title(part)}",
                    config={"source": key, "part": part},
                    is_required=True,
                )
                activities += 1
            self.stdout.write(
                f"  Added “{module.title}”: {', '.join(SOURCES[k] for k in keys_here)}."
            )

        if in_order:
            services.set_learning_order(version, CourseVersion.LearningOrder.SEQUENTIAL)
        self.stdout.write(
            f"{len(keys)} sources, {activities} Debug Lab activities, learning order: "
            f"{'in order' if in_order else 'any lesson'}."
        )
        if dry:
            raise _DryRun
        self.stdout.write(
            f"Done (slug “{course.slug}”). Nothing is published and nobody is enrolled. Review "
            "the draft in Studio, publish it, then enrol the interns."
        )
