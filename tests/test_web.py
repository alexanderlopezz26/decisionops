import csv
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from operations.models import AuditEvent, Case

CSV = b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n=case,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,70,30,open\n"


def upload():
    return SimpleUploadedFile("cases.csv", CSV, content_type="text/csv")


@pytest.fixture
def operator(django_user_model):
    return django_user_model.objects.create_user(username="coordinator", password="local-test-passphrase")


@pytest.mark.django_db
def test_api_authentication_and_csrf(client, operator):
    assert client.get("/api/v1/cases/").status_code == 401
    secure_client = Client(enforce_csrf_checks=True)
    secure_client.force_login(operator)
    assert secure_client.post("/api/v1/imports/", {"file": upload()}).status_code == 403


@pytest.mark.django_db
def test_import_api_and_filtered_backlog(client, operator):
    client.force_login(operator)
    first = client.post("/api/v1/imports/", {"file": upload()})
    second = client.post("/api/v1/imports/", {"file": upload()})
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert client.get(f"/api/v1/imports/{first.json()['id']}/").json()["valid_count"] == 1
    listing = client.get("/api/v1/cases/", {"status": "open", "category": "review", "page": 1})
    assert listing.json()["results"][0]["external_id"] == "=case"
    assert client.get("/api/v1/cases/", {"status": "closed"}).json()["count"] == 0
    assert client.get("/api/v1/cases/", {"due_before": "bad"}).status_code == 400
    assert AuditEvent.objects.filter(action="import_csv", actor=operator).count() == 1


@pytest.mark.django_db
def test_ui_flow_and_safe_csv_export(client, operator):
    assert client.get("/").status_code == 302
    assert client.post("/login/", {"username": operator.username, "password": "local-test-passphrase"}).status_code == 302
    response = client.post(reverse("imports"), {"file": upload()}, follow=True)
    assert response.status_code == 200
    assert b"cases.csv" in response.content
    assert b"=case" in client.get("/").content

    simulation = client.post(reverse("simulations"), {
        "as_of": "2026-01-02T09:00:00Z", "capacity": 30, "days": 1,
    }, follow=True)
    assert simulation.status_code == 200
    assert b"FIFO" in simulation.content and b"Weighted" in simulation.content
    run_id = simulation.resolver_match.kwargs["pk"]
    exported = client.get(reverse("export", args=[run_id]))
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.content.decode())))
    assert rows[0]["external_id"] == "'=case"
    assert rows[0]["estimated_effort_minutes"] == "30"


@pytest.mark.django_db
def test_simulation_api_validation_and_saved_results(client, operator):
    client.force_login(operator)
    client.post("/api/v1/imports/", {"file": upload()})
    assert client.post("/api/v1/simulations/", "{", content_type="application/json").status_code == 400
    response = client.post("/api/v1/simulations/", {
        "as_of": "2026-01-02T09:00:00Z", "capacity": 30, "days": 2,
    }, content_type="application/json")
    assert response.status_code == 201
    run = client.get(response.headers["Location"]).json()
    assert run["runs"][0]["metrics"]["processed"] == 1
    assert run["runs"][0]["metrics"]["on_time"] == 1
    assert client.get(f"/api/v1/simulations/{run['id']}/results/").json()["results"][0]["selected"]
    Case.objects.all().update(impact=10, status=Case.Status.CLOSED)
    saved = client.get(f"/api/v1/simulations/{run['id']}/results/").json()["results"][0]
    assert saved["impact"] == 70
    assert client.get("/api/v1/simulations/9999/").status_code == 404


@pytest.mark.django_db
def test_bounded_upload_and_simulation_requests(client, operator):
    client.force_login(operator)
    assert client.post("/api/v1/imports/", {"file": SimpleUploadedFile("big.csv", b"x" * (2 * 1024 * 1024 + 70_000))}).status_code == 400
    assert client.post("/api/v1/simulations/", {"capacity": 1}).status_code == 415
    data = {"as_of": "2200-01-01T00:00:00Z", "capacity": 1, "days": 1}
    assert client.post("/api/v1/simulations/", data, content_type="application/json").status_code == 400
    assert client.post("/api/v1/simulations/", {**data, "capacity": True}, content_type="application/json").status_code == 400
