from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from operations import views

urlpatterns = [
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", views.backlog, name="backlog"),
    path("imports/", views.imports, name="imports"),
    path("imports/<int:pk>/", views.import_detail, name="import-detail"),
    path("simulations/", views.simulations, name="simulations"),
    path("simulations/<int:pk>/", views.simulation_detail, name="simulation-detail"),
    path("simulations/<int:pk>/export/", views.export, name="export"),
    path("api/v1/cases/", views.api_cases, name="api-cases"),
    path("api/v1/cases/<int:pk>/", views.api_case, name="api-case"),
    path("api/v1/imports/", views.api_imports, name="api-imports"),
    path("api/v1/imports/<int:pk>/", views.api_import, name="api-import"),
    path("api/v1/simulations/", views.api_simulations, name="api-simulations"),
    path("api/v1/simulations/<int:pk>/", views.api_simulation, name="api-simulation"),
    path("api/v1/simulations/<int:pk>/results/", views.api_results, name="api-results"),
    path("api/v1/simulations/<int:pk>/export/", views.api_export, name="api-export"),
]
