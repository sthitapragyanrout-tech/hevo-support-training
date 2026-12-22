from django.urls import path

from . import views

app_name = "progress_api"

urlpatterns = [
    path("summary/", views.SummaryView.as_view(), name="summary"),
    path("courses/<int:version_id>/", views.CourseProgressView.as_view(), name="course"),
    path("courses/<int:version_id>/moved/", views.CourseMovedView.as_view(), name="course-moved"),
    path("activities/<int:pk>/start/", views.ActivityStartView.as_view(), name="activity-start"),
    path("activities/<int:pk>/run/", views.ActivityRunView.as_view(), name="activity-run"),
    path(
        "activities/<int:pk>/run/state/",
        views.ActivityRunStateView.as_view(),
        name="activity-run-state",
    ),
    path(
        "activities/<int:pk>/complete/",
        views.ActivityCompleteView.as_view(),
        name="activity-complete",
    ),
    path(
        "activities/<int:pk>/attempts/",
        views.ActivityAttemptView.as_view(),
        name="activity-attempts",
    ),
    path("activities/<int:pk>/watch/", views.ActivityWatchView.as_view(), name="activity-watch"),
    path("lessons/<int:pk>/complete/", views.LessonCompleteView.as_view(), name="lesson-complete"),
]
