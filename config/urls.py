from django.contrib.auth.views import LogoutView
from django.urls import path

from operations import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("system/", views.system_status, name="system-status"),
    path("setup/", views.initial_setup, name="initial-setup"),
    path("users/", views.user_management, name="user-management"),
    path("users/<int:pk>/actions/", views.user_action, name="user-action"),
    path("account/", views.account_security, name="account-security"),
    path("remote-auth/", views.remote_auth, name="remote-auth"),
    path("remote-auth/logout/", views.remote_auth_logout, name="remote-auth-logout"),
    path("login/", views.WorkspaceLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", views.backlog, name="backlog"),
    path("imports/", views.imports, name="imports"),
    path("imports/<int:pk>/", views.import_detail, name="import-detail"),
    path("simulations/", views.simulations, name="simulations"),
    path("simulations/<int:pk>/", views.simulation_detail, name="simulation-detail"),
    path("simulations/<int:pk>/day-plan/", views.day_planning, name="day-planning"),
    path("simulations/<int:pk>/day-plan/publish/", views.publish_day_plan, name="publish-day-plan"),
    path("simulations/<int:pk>/export/", views.export, name="export"),
    path("simulations/<int:pk>/publish/", views.publish_queue, name="publish-queue"),
    path("work-queues/", views.work_queues, name="work-queues"),
    path("work-queues/<int:pk>/", views.work_queue, name="work-queue"),
    path("work-queues/<int:pk>/replan/", views.replan_queue, name="replan-queue"),
    path("work-items/<int:pk>/actions/", views.work_item_action, name="work-item-action"),
    path("api/v1/cases/", views.api_cases, name="api-cases"),
    path("api/v1/cases/<int:pk>/", views.api_case, name="api-case"),
    path("api/v1/imports/", views.api_imports, name="api-imports"),
    path("api/v1/imports/<int:pk>/", views.api_import, name="api-import"),
    path("api/v1/simulations/", views.api_simulations, name="api-simulations"),
    path("api/v1/simulations/<int:pk>/", views.api_simulation, name="api-simulation"),
    path("api/v1/simulations/<int:pk>/results/", views.api_results, name="api-results"),
    path("api/v1/simulations/<int:pk>/export/", views.api_export, name="api-export"),
    path("api/v1/simulations/<int:pk>/day-plan/", views.api_day_plan, name="api-day-plan"),
]
