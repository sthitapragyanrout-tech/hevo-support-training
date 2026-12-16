"""Every file that takes row locks, and how many places in it do (see test_lock_order).

Each place has a `lockorder.take(level)` right before it; the levels are in apps/lockorder.py.
"""

SITES = {
    "bot_sim/gate.py": 1,
    "bot_sim/importing.py": 1,
    "bot_sim/services.py": 5,
    "catalog/services.py": 2,  # get_or_create_draft, lock_course (both COURSE)
    "certification/services.py": 4,
    "debug_lab/services.py": 1,  # DEBUG_LAB: one result row per source and part
    "enrollment/locks.py": 4,
    "enrollment/migration.py": 5,
    "enrollment/modules.py": 1,
    "enrollment/services.py": 5,
    "manual_sim/assignments.py": 2,
    "manual_sim/quiz_reviews.py": 2,
    "manual_sim/services.py": 8,
    "progress/locks.py": 4,
    "progress/release.py": 1,
    "progress/runs.py": 4,
    "progress/schedules.py": 1,
    "progress/services.py": 1,
    "enrollment/impact.py": 1,  # RULES: a group's module settings
    "live/locks.py": 2,  # LIVE_SESSION (one session; several, in id order)
    "progress/visibility.py": 4,  # QUIZ_SETTINGS ×2, PROGRESS ×2 (pause, resume)
    "progress/watching.py": 1,
}
