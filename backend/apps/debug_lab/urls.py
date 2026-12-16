from django.urls import path

from . import views

app_name = "debug_lab"

urlpatterns = [
    path("launch/", views.LaunchView.as_view(), name="launch"),
    path("results/", views.ResultsView.as_view(), name="results"),
    path("scorecards/", views.ScorecardsView.as_view(), name="scorecards"),
]
