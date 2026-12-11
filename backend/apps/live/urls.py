from django.urls import path

from . import views

app_name = "live_api"

urlpatterns = [
    path("courses/<int:course_id>/sessions/", views.CourseSessionsView.as_view(), name="course"),
    path("sessions/<int:pk>/", views.SessionView.as_view(), name="session"),
]
