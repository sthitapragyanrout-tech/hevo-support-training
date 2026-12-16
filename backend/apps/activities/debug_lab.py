"""Debug Lab activities: work done in Debug Lab, the separate simulation app (its own repo and
server), where interns build a Hevo pipeline on a practice database and investigate the incidents
that break it.

An activity names one *source* (MySQL, PostgreSQL...) and one *part* (A: docs and logs, B:
internal tools). It completes when Debug Lab reports that the learner has submitted every
incident switched on for that source and part (see `apps.debug_lab`). The learner never marks it
complete, and nothing here is scored by this app: the trainer grades in Debug Lab.

Until the two apps are connected (`DEBUG_LAB_URL` and `DEBUG_LAB_SECRET` set), the activity is
only a link and never holds a lesson up.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings

# Debug Lab's own keys and names (`sources/__init__.py` in its repo). Keep in step when it adds one.
SOURCES: dict[str, str] = {
    "mysql": "MySQL",
    "postgres": "PostgreSQL",
    "mssql": "SQL Server",
    "mongodb": "MongoDB",
    "rest_api": "REST API",
    "gsheets": "Google Sheets",
    "gdrive": "Google Drive",
    "s3": "Amazon S3",
    "platform": "Models & dbt",
}
# Shown to people as these names; Debug Lab itself calls them Part A and Part B.
PARTS: dict[str, str] = {
    "A": "Level 1: Debug with logs and docs",
    "B": "Level 2: Debug with internal tools",
}
# Sources that only have Part A in Debug Lab.
PART_A_ONLY = frozenset({"gsheets", "gdrive", "s3"})


def check_complete(config: Any) -> list[str]:
    source, part = config.get("source"), config.get("part")
    problems = []
    if source not in SOURCES:
        problems.append("Choose the Debug Lab source.")
    if part not in PARTS:
        problems.append("Choose Level 1 or Level 2.")
    if source in PART_A_ONLY and part == "B":
        problems.append(f"{SOURCES[source]} has only Level 1 in Debug Lab.")
    return problems


def is_connected(config: Any = None) -> bool:
    """Whether Debug Lab reports results to this app. Until it does, an activity can't be finished
    here, so it must not block a lesson."""
    return bool(settings.DEBUG_LAB_URL and settings.DEBUG_LAB_SECRET)


def learner_view(config: Any) -> dict[str, Any]:
    source, part = config.get("source"), config.get("part")
    return {
        "source": source,
        "part": part,
        "source_label": SOURCES.get(source, ""),
        "part_label": PARTS.get(part, ""),
    }
