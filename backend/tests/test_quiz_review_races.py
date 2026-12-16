"""Two mentors claiming the same written-quiz review at the same moment (real competing
transactions, Postgres only): exactly one holds it. The review row used to be locked in the same
query that loaded who holds it, so a mentor who waited saw the claim's id but not the claimer and
took it too."""

import threading

import pytest
from django.db import connection

from apps.manual_sim import quiz_reviews
from apps.manual_sim.errors import SimError
from apps.manual_sim.models import QuizReview
from apps.progress import services as progress
from tests.written_quiz_helpers import ALL_RIGHT, cast, written_course

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor == "sqlite", reason="needs row locks"),
]


def run_together(jobs):
    results: list = [None] * len(jobs)
    barrier = threading.Barrier(len(jobs))

    def worker(i, job):
        try:
            barrier.wait()
            results[i] = ("ok", job())
        except SimError as exc:
            results[i] = ("refused", exc)
        except Exception as exc:  # a crash is a failure, and says what it was
            results[i] = ("crashed", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@pytest.mark.parametrize("round_", range(3))
def test_only_one_mentor_can_hold_a_quiz_review(make_role_user, round_):
    w = written_course(make_role_user, title=f"W{round_}")
    w.update(cast(make_role_user))
    progress.submit_attempt(w["learner"], w["quiz"].pk, ALL_RIGHT)
    review = QuizReview.objects.get(user=w["learner"], state="submitted")
    results = run_together(
        [
            lambda: quiz_reviews.claim(w["mentor"], review.pk),
            lambda: quiz_reviews.claim(w["mentor2"], review.pk),
        ]
    )
    kinds = sorted(k for k, _ in results)
    assert kinds == ["ok", "refused"], results
    review.refresh_from_db()
    assert review.claimed_by in (w["mentor"], w["mentor2"])
