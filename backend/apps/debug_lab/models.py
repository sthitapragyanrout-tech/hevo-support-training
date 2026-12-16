"""What Debug Lab last reported about one person's work on one source and part.

Debug Lab is the source of truth; this is a copy, rewritten in place each time it reports (every
report is a full snapshot, so a repeated or late one can't add anything twice). It belongs to the
person, not to a course version: the same work counts for any Debug Lab activity with that source
and part, in whichever version they are on.
"""

from django.conf import settings
from django.db import models


class DebugLabResult(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="debug_lab_results"
    )
    source = models.CharField(max_length=32)
    part = models.CharField(max_length=1)
    # Incidents submitted (or graded) out of the incidents switched on for this source and part.
    done = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    # The trainer's grading: how many are graded, their points (rubric minus hint penalties) and
    # the most those graded incidents could have scored.
    graded = models.PositiveIntegerField(default=0)
    trainer_sum = models.FloatField(default=0)
    trainer_max = models.FloatField(default=0)
    # The points Debug Lab counts toward the intern's score (its "score_to_tool" rule: the
    # trainer's grade, or the AI review's until the trainer grades) and the most those incidents
    # could have scored.
    score_sum = models.FloatField(default=0)
    score_max = models.FloatField(default=0)
    # Debug Lab's own switch: may interns see their trainer scores?
    interns_see_scores = models.BooleanField(default=False)
    # [{id, title, status, score, max, submitted_at, graded_at}] as Debug Lab reported them.
    incidents = models.JSONField(default=list, blank=True)
    # When Debug Lab took the snapshot (older ones are ignored) and when it arrived here.
    snapshot_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "source", "part"], name="debug_lab_one_result")
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.source}/{self.part}: {self.done}/{self.total}"

    @property
    def complete(self) -> bool:
        return self.total > 0 and self.done >= self.total

    @property
    def score(self) -> float | None:
        """0–1 over the graded incidents, or None until one is graded."""
        if not self.graded or self.trainer_max <= 0:
            return None
        return round(max(0.0, min(1.0, self.trainer_sum / self.trainer_max)), 4)
