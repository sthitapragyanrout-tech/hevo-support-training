"""What moving an intern to another group does to the live sessions they see (`apps.live`),
for the group-change preview. Kept apart so enrollment doesn't import the live app at load."""

from __future__ import annotations

from typing import Any


def group_change(enrollment, program_id: int | None) -> dict[str, Any]:
    """{"rows": sessions gained and lost, "inputs": what the preview token covers}."""
    try:
        from apps.live import access as live_access
    except ImportError:  # the live app isn't installed
        return {"rows": {"gaining": [], "losing": [], "kept_off": []}, "inputs": []}
    return live_access.group_change(enrollment, program_id)
