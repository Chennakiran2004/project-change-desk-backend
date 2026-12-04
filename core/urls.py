from django.urls import path

from . import views

# No trailing slashes, matching the paths the React app calls.
urlpatterns = [
    path("auth/login", views.LoginView.as_view()),
    path("auth/me", views.MeView.as_view()),
    path("auth/logout", views.LogoutView.as_view()),

    path("projects", views.ProjectListView.as_view()),
    path("projects/<int:project_id>", views.ProjectDetailView.as_view()),
    path("projects/<int:project_id>/versions", views.VersionListView.as_view()),
    path("projects/<int:project_id>/versions/<int:version_number>", views.VersionDetailView.as_view()),
    path("projects/<int:project_id>/comparisons", views.ComparisonListView.as_view()),

    path("comparisons/<int:comparison_id>", views.ComparisonDetailView.as_view()),
    path("comparisons/<int:comparison_id>/retry", views.ComparisonRetryView.as_view()),

    path("changes", views.ChangeListView.as_view()),
    path("changes/<int:change_id>/decision", views.ChangeDecisionView.as_view()),
    path("changes/<int:change_id>/history", views.ChangeHistoryView.as_view()),

    path("feed", views.FeedView.as_view()),
    path("alerts", views.AlertListView.as_view()),
    path("alerts/<int:alert_id>/read", views.AlertReadView.as_view()),
]
