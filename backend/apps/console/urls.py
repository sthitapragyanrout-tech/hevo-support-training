from django.urls import path

from apps.bot_sim import console as practice
from apps.certification import views as certificates
from apps.enrollment import console as enrollments
from apps.live import console as live
from apps.manual_sim import console as ratings
from apps.manual_sim import quiz_console as quiz_reviews

from . import audit_views, courses, results, roles, signins, users

app_name = "console_api"

urlpatterns = [
    # Learner results
    path("results/courses/", results.ResultCoursesView.as_view(), name="result-courses"),
    path("results/dashboard/", results.DashboardView.as_view(), name="dashboard"),
    path("results/learners/", results.LearnerListView.as_view(), name="learners"),
    path("results/learners/<int:user_id>/", results.LearnerDetailView.as_view(), name="learner"),
    path(
        "results/learners/<int:user_id>/activities/<int:activity_id>/attempts/",
        results.ResetAttemptsView.as_view(),
        name="reset-attempts",
    ),
    path(
        "results/learners/<int:user_id>/activities/<int:activity_id>/unlock/",
        results.UnlockQuizView.as_view(),
        name="quiz-unlock",
    ),
    path(
        "results/learners/<int:user_id>/activities/<int:activity_id>/extend/",
        results.ExtendQuizView.as_view(),
        name="quiz-extend",
    ),
    *[
        path(
            f"results/learners/<int:user_id>/activities/<int:activity_id>/{segment}/",
            view.as_view(),
            name=f"quiz-{segment}",
        )
        for segment, view in (
            ("pause", results.PauseQuizView),
            ("resume", results.ResumeQuizView),
            ("reset-time", results.ResetTimeQuizView),
            ("end", results.EndQuizView),
            ("withdraw", results.WithdrawQuizView),
        )
    ],
    path("results/quizzes/", results.QuizListView.as_view(), name="quizzes"),
    path("results/quizzes/<int:activity_id>/", results.QuizDetailView.as_view(), name="quiz"),
    path(
        "results/quizzes/<int:activity_id>/publish/",
        results.PublishResultsView.as_view(),
        name="quiz-publish",
    ),
    path(
        "results/quizzes/<int:activity_id>/schedule/",
        results.QuizScheduleView.as_view(),
        name="quiz-schedule",
    ),
    path(
        "results/quizzes/<int:activity_id>/visibility/",
        results.QuizVisibilityView.as_view(),
        name="quiz-visibility",
    ),
    path("results/export/", results.ResultsExportView.as_view(), name="results-export"),
    # Practice tickets: the scenario bank and transcripts
    path("practice/options/", practice.OptionsView.as_view(), name="practice-options"),
    path("practice/scenarios/", practice.ScenarioListView.as_view(), name="practice-scenarios"),
    path(
        "practice/scenarios/generate/",
        practice.GenerateView.as_view(),
        name="practice-generate",
    ),
    path(
        "practice/scenarios/<int:pk>/",
        practice.ScenarioDetailView.as_view(),
        name="practice-scenario",
    ),
    path(
        "practice/scenarios/<int:pk>/approve/",
        practice.ApproveView.as_view(),
        name="practice-approve",
    ),
    path(
        "practice/scenarios/<int:pk>/retire/", practice.RetireView.as_view(), name="practice-retire"
    ),
    path(
        "practice/scenarios/<int:pk>/restore/",
        practice.RestoreView.as_view(),
        name="practice-restore",
    ),
    path("practice/imports/", practice.ImportListView.as_view(), name="practice-imports"),
    path("practice/imports/<int:pk>/", practice.ImportDetailView.as_view(), name="practice-import"),
    path(
        "practice/imports/<int:pk>/revert/",
        practice.ImportRevertView.as_view(),
        name="practice-import-revert",
    ),
    path("practice/settings/", practice.SettingsView.as_view(), name="practice-settings"),
    path("practice/top-up/", practice.TopUpView.as_view(), name="practice-top-up"),
    path(
        "results/sessions/<int:session_id>/",
        practice.TranscriptView.as_view(),
        name="practice-session",
    ),
    # Mentor-rated simulations: the review queue and the trainer's actions on a case
    path("ratings/queue/", ratings.QueueView.as_view(), name="ratings-queue"),
    path("ratings/mentors/", ratings.MentorsView.as_view(), name="ratings-mentors"),
    path("ratings/stats/", ratings.StatsView.as_view(), name="ratings-stats"),
    path("ratings/submissions/<int:pk>/", ratings.ThreadView.as_view(), name="ratings-thread"),
    path("ratings/submissions/<int:pk>/claim/", ratings.ClaimView.as_view(), name="ratings-claim"),
    path(
        "ratings/submissions/<int:pk>/release/",
        ratings.ReleaseView.as_view(),
        name="ratings-release",
    ),
    path(
        "ratings/submissions/<int:pk>/reassign/",
        ratings.ReassignView.as_view(),
        name="ratings-reassign",
    ),
    path("ratings/submissions/<int:pk>/draft/", ratings.DraftView.as_view(), name="ratings-draft"),
    path("ratings/submissions/<int:pk>/rate/", ratings.RateView.as_view(), name="ratings-rate"),
    # Written answers of a quiz: the same queue, their own page and actions
    path("ratings/quiz-reviews/<int:pk>/", quiz_reviews.ThreadView.as_view(), name="quiz-thread"),
    path(
        "ratings/quiz-reviews/<int:pk>/claim/",
        quiz_reviews.ClaimView.as_view(),
        name="quiz-claim",
    ),
    path(
        "ratings/quiz-reviews/<int:pk>/release/",
        quiz_reviews.ReleaseView.as_view(),
        name="quiz-release",
    ),
    path(
        "ratings/quiz-reviews/<int:pk>/reassign/",
        quiz_reviews.ReassignView.as_view(),
        name="quiz-reassign",
    ),
    path("ratings/quiz-reviews/<int:pk>/rate/", quiz_reviews.RateView.as_view(), name="quiz-rate"),
    path(
        "ratings/cases/<int:case_id>/extend/", ratings.ExtendView.as_view(), name="ratings-extend"
    ),
    path("ratings/cases/<int:case_id>/waive/", ratings.WaiveView.as_view(), name="ratings-waive"),
    path("ratings/cases/<int:case_id>/close/", ratings.CloseView.as_view(), name="ratings-close"),
    path(
        "ratings/cases/<int:case_id>/reopen/", ratings.ReopenView.as_view(), name="ratings-reopen"
    ),
    # Courses back-office
    # Enrollment: who is on which course, programs, mentors
    path("enrollments/", enrollments.EnrollmentListView.as_view(), name="enrollments"),
    path("enrollments/options/", enrollments.OptionsView.as_view(), name="enrollment-options"),
    path("enrollments/people/", enrollments.PeopleView.as_view(), name="enrollment-people"),
    path("enrollments/bulk/", enrollments.BulkView.as_view(), name="enrollment-bulk"),
    path(
        "enrollments/bulk/modules/",
        enrollments.BulkModulesView.as_view(),
        name="enrollment-bulk-modules",
    ),
    path(
        "enrollments/bulk/mentor/",
        enrollments.BulkMentorView.as_view(),
        name="enrollment-bulk-mentor",
    ),
    path(
        "enrollments/bulk/mark-complete/",
        enrollments.BulkMarkCompleteView.as_view(),
        name="enrollment-bulk-mark-complete",
    ),
    path(
        "enrollments/bulk/move/",
        enrollments.BulkMigrateView.as_view(),
        name="enrollment-bulk-move",
    ),
    path(
        "enrollments/start-date/",
        enrollments.StartDateView.as_view(),
        name="enrollment-start-dates",
    ),
    path(
        "enrollments/<int:pk>/start-date/",
        enrollments.StartDateView.as_view(),
        name="enrollment-start-date",
    ),
    path(
        "enrollments/<int:pk>/withdraw/",
        enrollments.WithdrawView.as_view(),
        name="enrollment-withdraw",
    ),
    path(
        "enrollments/<int:pk>/reenroll/",
        enrollments.ReenrollView.as_view(),
        name="enrollment-reenroll",
    ),
    path(
        "enrollments/<int:pk>/mentor/", enrollments.MentorView.as_view(), name="enrollment-mentor"
    ),
    path("enrollments/<int:pk>/group/", enrollments.GroupView.as_view(), name="enrollment-group"),
    path(
        "courses/<int:course_id>/groups/modules/",
        enrollments.CourseGroupModulesView.as_view(),
        name="course-group-modules",
    ),
    path(
        "courses/<int:course_id>/groups/<int:program_id>/modules/",
        enrollments.CourseGroupModulesView.as_view(),
        name="course-group-module-settings",
    ),
    path(
        "enrollments/<int:pk>/modules/",
        enrollments.ModulesView.as_view(),
        name="enrollment-modules",
    ),
    path(
        "enrollments/<int:pk>/migration/",
        enrollments.MigrationPreviewView.as_view(),
        name="enrollment-migration",
    ),
    path(
        "enrollments/<int:pk>/migrate/",
        enrollments.MigrateView.as_view(),
        name="enrollment-migrate",
    ),
    path("programs/", enrollments.ProgramListView.as_view(), name="programs"),
    path("programs/<int:pk>/", enrollments.ProgramDetailView.as_view(), name="program"),
    path(
        "programs/<int:pk>/members/",
        enrollments.ProgramMembersView.as_view(),
        name="program-members",
    ),
    path(
        "programs/<int:pk>/archive/",
        enrollments.ProgramArchiveView.as_view(),
        name="program-archive",
    ),
    path(
        "programs/<int:pk>/restore/",
        enrollments.ProgramRestoreView.as_view(),
        name="program-restore",
    ),
    path(
        "programs/<int:pk>/enroll-missing/",
        enrollments.ProgramCatchUpView.as_view(),
        name="program-enroll-missing",
    ),
    path(
        "certificates/<int:pk>/revoke/",
        certificates.RevokeView.as_view(),
        name="certificate-revoke",
    ),
    path(
        "certificates/<int:pk>/restore/",
        certificates.RestoreView.as_view(),
        name="certificate-restore",
    ),
    path("courses/", courses.CourseListView.as_view(), name="courses"),
    path("courses/<int:course_id>/", courses.CourseDetailView.as_view(), name="course"),
    path(
        "courses/<int:course_id>/schedule/",
        courses.CourseScheduleView.as_view(),
        name="course-schedule",
    ),
    path(
        "courses/<int:course_id>/archive/",
        courses.CourseArchiveView.as_view(),
        name="course-archive",
    ),
    path(
        "courses/<int:course_id>/restore/",
        courses.CourseRestoreView.as_view(),
        name="course-restore",
    ),
    # Users and roles
    path("users/", users.UserListView.as_view(), name="users"),
    path("users/<int:user_id>/", users.UserDetailView.as_view(), name="user"),
    path("users/<int:user_id>/set-password/", users.SetPasswordView.as_view(), name="set-password"),
    path("users/<int:user_id>/unlock/", users.UnlockView.as_view(), name="unlock"),
    path("users/<int:user_id>/roles/", users.UserRolesView.as_view(), name="user-roles"),
    path("roles/", roles.RoleListView.as_view(), name="roles"),
    path("roles/new/", roles.RoleCreateView.as_view(), name="role-create"),
    path("roles/options/", roles.RoleOptionsView.as_view(), name="role-options"),
    path("roles/<int:role_id>/", roles.RoleDetailView.as_view(), name="role"),
    path(
        "roles/<int:role_id>/permissions/",
        roles.RolePermissionsView.as_view(),
        name="role-permissions",
    ),
    path("signins/", signins.SignInListView.as_view(), name="signins"),
    # Live sessions
    path("live/options/", live.OptionsView.as_view(), name="live-options"),
    path("live/sessions/", live.SessionsView.as_view(), name="live-sessions"),
    path("live/sessions/<int:pk>/", live.SessionDetailView.as_view(), name="live-session"),
    path(
        "live/sessions/<int:pk>/groups/",
        live.SessionGroupsView.as_view(),
        name="live-session-groups",
    ),
    path(
        "live/sessions/<int:pk>/materials/",
        live.MaterialsView.as_view(),
        name="live-materials",
    ),
    path(
        "live/sessions/<int:pk>/linkable/",
        live.LinkableView.as_view(),
        name="live-linkable",
    ),
    path(
        "live/sessions/<int:pk>/materials/order/",
        live.MaterialOrderView.as_view(),
        name="live-materials-order",
    ),
    path(
        "live/sessions/<int:pk>/materials/<int:material_id>/",
        live.MaterialDetailView.as_view(),
        name="live-material",
    ),
    path(
        "live/sessions/<int:pk>/recordings/",
        live.RecordingUploadView.as_view(),
        name="live-recordings",
    ),
    path(
        "live/sessions/<int:pk>/recordings/<int:material_id>/retry/",
        live.RecordingRetryView.as_view(),
        name="live-recording-retry",
    ),
    path(
        "enrollments/<int:pk>/sessions/",
        live.EnrollmentSessionsView.as_view(),
        name="enrollment-sessions",
    ),
    # Audit log
    path("audit/", audit_views.AuditListView.as_view(), name="audit"),
    path("audit/actions/", audit_views.AuditActionsView.as_view(), name="audit-actions"),
]
