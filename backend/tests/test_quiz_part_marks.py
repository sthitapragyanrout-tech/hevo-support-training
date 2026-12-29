"""Part marks for multiple-answer questions (`part_marks: true` on a quiz).

The rule: a multiple-answer question is worth one mark per correct option. Picking only correct
options earns one mark for each of them; picking any wrong option earns 0, however many correct
ones were picked too. Single-answer questions stay at 1 mark. Without the setting nothing changes:
every question is worth 1, all-or-nothing."""

import json

import pytest
from django.urls import reverse

from apps.accounts.models import Role
from apps.activities import quiz, registry
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.manual_sim import quiz_console, quiz_reviews
from apps.manual_sim.models import QuizReview
from apps.progress import services as progress
from apps.progress.models import ActivityAttempt
from tests.written_quiz_helpers import WRITTEN, cast, written_course

SINGLE = {"text": "One", "choices": ["A", "B", "C", "D"], "answer": 1, "explanation": "B."}
TWO = {"text": "Two right", "choices": ["A", "B", "C", "D"], "answer": [0, 2]}
THREE = {"text": "Three right", "choices": ["A", "B", "C", "D"], "answer": [0, 1, 3]}
QUESTIONS = [SINGLE, TWO, THREE]  # 1 + 2 + 3 = 6 marks with part marks, 3 without


def config(**extra):
    return {"questions": QUESTIONS, "part_marks": True, **extra}


def marks_for(question, picked, cfg=None):
    return quiz.choice_detail(question, picked, cfg or config())


class TestTheRule:
    @pytest.mark.parametrize(
        ("picked", "marks"),
        [
            ([0, 2], 2),  # both correct options
            ([0], 1),  # one of the two
            ([2], 1),
            ([0, 1], 0),  # a correct one and a wrong one
            ([0, 2, 3], 0),  # both correct, plus a wrong one
            ([1], 0),  # only a wrong one
            ([0, 1, 2, 3], 0),  # everything
            ([], 0),  # nothing (an unanswered question in a timed quiz)
        ],
    )
    def test_two_correct_options(self, picked, marks):
        assert marks_for(TWO, picked) == {"kind": "choice", "marks": marks, "max": 2}

    @pytest.mark.parametrize(
        ("picked", "marks"),
        [
            ([0, 1, 3], 3),
            ([0, 1], 2),
            ([1, 3], 2),
            ([3], 1),
            ([0, 1, 2], 0),  # two correct, one wrong
            ([2], 0),
            ([0, 1, 2, 3], 0),
        ],
    )
    def test_three_correct_options(self, picked, marks):
        assert marks_for(THREE, picked) == {"kind": "choice", "marks": marks, "max": 3}

    def test_order_and_repeats_do_not_matter(self):
        assert marks_for(THREE, [3, 0, 0])["marks"] == 2

    def test_a_single_answer_question_stays_one_mark_all_or_nothing(self):
        assert marks_for(SINGLE, [1]) is True
        assert marks_for(SINGLE, [0]) is False
        assert quiz.choice_worth(SINGLE, config()) == 1

    def test_without_part_marks_a_multiple_answer_question_is_all_or_nothing(self):
        plain = {"questions": QUESTIONS}
        assert marks_for(TWO, [0, 2], plain) is True
        assert marks_for(TWO, [0], plain) is False
        assert quiz.choice_worth(TWO, plain) == 1

    def test_only_a_true_setting_turns_it_on(self):
        for value in (None, False, "true", 1):
            assert quiz.part_marks({"questions": QUESTIONS, "part_marks": value}) is False
        assert quiz.part_marks(config()) is True


class TestScoring:
    def test_totals_count_one_mark_per_correct_option(self):
        assert quiz.total_points(config()) == 6
        assert quiz.total_points({"questions": QUESTIONS}) == 3

    def test_written_questions_still_add_their_marks(self):
        assert quiz.total_points(config(questions=[*QUESTIONS, WRITTEN])) == 6 + 4

    def test_score_is_points_earned_over_points_on_offer(self):
        result = quiz.score(config(pass_threshold=0.5), [[1], [0], [0, 1]])
        assert (result.correct, result.total) == (1 + 1 + 2, 6)
        assert result.score == pytest.approx(4 / 6)
        assert result.needed == 3 and result.passed is True
        assert result.results == [
            True,
            {"kind": "choice", "marks": 1, "max": 2},
            {"kind": "choice", "marks": 2, "max": 3},
        ]

    def test_a_wrong_option_costs_the_whole_question(self):
        result = quiz.score(config(pass_threshold=0.7), [[1], [0, 2, 3], [0, 1, 3]])
        assert (result.correct, result.total) == (4, 6)
        assert result.needed == 5 and result.passed is False

    def test_the_pass_mark_is_over_points(self):
        # 70% of 6 points is 4.2, so 5 are needed (4 of 6 is 67%).
        assert quiz.score(config(pass_threshold=0.7), [[1], [0], [0, 1]]).passed is False
        assert quiz.score(config(pass_threshold=0.7), [[1], [0, 2], [0, 1]]).passed is True

    def test_without_part_marks_scores_are_exactly_as_before(self):
        plain = {"questions": QUESTIONS, "pass_threshold": 0.6}
        result = quiz.score(plain, [[1], [0], [0, 1, 3]])
        assert (result.correct, result.total, result.needed) == (2, 3, 2)
        assert result.results == [True, False, True]

    def test_stored_results_tally_back_to_the_same_points(self):
        result = quiz.score(config(), [[1], [0], [0, 1]])
        assert quiz.tally(result.results) == (4, 6)

    def test_old_all_bool_results_tally_as_before(self):
        assert quiz.tally([True, False, True]) == (2, 3)


class TestChoosingSeveralOptions:
    def test_a_multiple_answer_question_takes_several_picks(self):
        assert quiz.validate_answers(config(), [[1], [0, 2], [0, 1, 3]]) == [[1], [0, 2], [0, 1, 3]]

    def test_a_single_answer_question_still_takes_one(self):
        with pytest.raises(quiz.InvalidAnswers, match="single answer"):
            quiz.validate_answers(config(), [[0, 1], [0], [0]])

    def test_the_learner_is_told_which_questions_take_several(self):
        view = quiz.learner_view(config())
        assert [q["multiple"] for q in view["questions"]] == [False, True, True]


class TestWhatLearnersSee:
    def test_the_view_says_results_are_in_points_but_not_what_each_question_is_worth(self):
        view = quiz.learner_view(config())
        assert view["part_marks"] is True
        raw = repr(view)
        assert "max" not in raw and "answer" not in raw and "worth" not in raw
        assert all(set(q) == {"text", "choices", "multiple"} for q in view["questions"])

    def test_no_flag_without_the_setting(self):
        assert "part_marks" not in quiz.learner_view({"questions": QUESTIONS})

    def test_a_scheduled_quiz_offers_its_part_mark_total(self):
        view = quiz.learner_view(config(time_limit_minutes=30))
        assert view["points"] == 6 and view["questions"] == []

    def test_the_review_shows_marks_on_part_mark_questions(self):
        result = quiz.score(config(), [[1], [0], [0, 1, 2]])
        items = quiz.review(config(), result, reveal=False)
        assert items[0] == {"correct": True}
        assert items[1] == {"correct": False, "marks": 1, "max": 2}
        assert items[2] == {"correct": False, "marks": 0, "max": 3}

    def test_full_marks_count_as_correct(self):
        result = quiz.score(config(), [[1], [0, 2], [0, 1, 3]])
        items = quiz.review(config(), result, reveal=True)
        assert items[1]["correct"] is True and items[1]["marks"] == 2
        assert items[2]["correct_answers"] == [0, 1, 3]

    def test_the_setting_is_in_the_editors_schema(self):
        props = registry.get_type("mcq").config_schema["properties"]
        assert props["part_marks"]["type"] == "boolean"


# ------------------------------------------------------------------ end to end


@pytest.fixture
def choice_quiz(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="author", email="a@example.com")
    course = catalog.create_course(title="Course", user=author)
    version = catalog.open_version(course)
    module = catalog.add_node(version.root_node, title="M")
    lesson = catalog.add_node(module, title="Lesson")
    activity = Activity.objects.create(
        content_node=lesson,
        activity_type="mcq",
        title="Quiz",
        config=config(pass_threshold=0.7),
        max_attempts=3,
    )
    version.publish(author)
    return activity


def post(client, activity, answers):
    return client.post(
        reverse("progress_api:activity-attempts", args=[activity.id]),
        data=json.dumps({"answers": answers}),
        content_type="application/json",
    )


@pytest.mark.django_db
class TestSubmitting:
    def test_an_attempt_is_scored_and_stored_in_marks(self, client, make_role_user, choice_quiz):
        client.force_login(make_role_user(Role.Name.LEARNER))
        body = post(client, choice_quiz, [[1], [0], [0, 1, 3]]).json()
        assert (body["correct"], body["total"], body["needed"]) == (5, 6, 5)
        assert body["passed"] is True and body["score"] == pytest.approx(5 / 6)
        # Passed, so the key is revealed too; the marks are what matter here.
        assert {k: body["review"][1][k] for k in ("correct", "marks", "max")} == {
            "correct": False,
            "marks": 1,
            "max": 2,
        }
        attempt = ActivityAttempt.objects.get()
        assert attempt.details == [
            True,
            {"kind": "choice", "marks": 1, "max": 2},
            {"kind": "choice", "marks": 3, "max": 3},
        ]
        assert body["history"][0]["correct"] == 5 and body["history"][0]["total"] == 6

    def test_reloading_the_result_shows_the_same_marks(self, client, make_role_user, choice_quiz):
        client.force_login(make_role_user(Role.Name.LEARNER))
        post(client, choice_quiz, [[0], [0, 1], [0, 1]])
        latest = client.get(
            reverse("progress_api:activity-attempts", args=[choice_quiz.id])
        ).json()["latest"]
        assert (latest["correct"], latest["total"]) == (2, 6)
        assert latest["review"][1] == {"correct": False, "marks": 0, "max": 2}
        assert latest["review"][2] == {"correct": False, "marks": 2, "max": 3}


@pytest.fixture
def mixed(make_role_user):
    cfg = {"questions": [SINGLE, TWO, THREE, WRITTEN], "pass_threshold": 0.7, "part_marks": True}
    world = written_course(make_role_user, config=cfg, title="PartMarks")
    world.update(cast(make_role_user))
    return world


@pytest.mark.django_db
class TestWithWrittenQuestions:
    def test_choice_marks_wait_with_the_written_answer_and_land_on_the_attempt(self, mixed):
        progress.submit_attempt(mixed["learner"], mixed["quiz"].pk, [[1], [2], [0, 3], "Resync."])
        review = QuizReview.objects.get(user=mixed["learner"])
        assert (review.auto_earned, review.auto_possible) == (1 + 1 + 2, 6)

        page = quiz_console.thread_payload(mixed["mentor"], review, review.submitted_at)
        assert page["points_possible"] == 6 + 4
        assert page["questions"][1]["marks"] == 1 and page["questions"][1]["max"] == 2
        assert page["questions"][1]["correct"] is False

        quiz_reviews.rate(mixed["mentor"], review.pk, {3: 3})
        attempt = ActivityAttempt.objects.get(user=mixed["learner"])
        assert attempt.details[1] == {"kind": "choice", "marks": 1, "max": 2}
        assert attempt.details[2] == {"kind": "choice", "marks": 2, "max": 3}
        assert quiz.tally(attempt.details) == (4 + 3, 10)
        assert attempt.score == pytest.approx(7 / 10) and attempt.passed is True
