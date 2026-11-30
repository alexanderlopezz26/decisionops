import csv
import io
import re

import pytest
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django.test import Client
from django.urls import reverse

from operations.models import AuditEvent, Case

CSV = b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n=case,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,70,30,open\n"


def test_local_account_provisioning_validates_password_strength():
    with pytest.raises(ValidationError):
        validate_password("12345678")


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


@pytest.mark.parametrize("url", ["/imports/", "/api/v1/imports/"])
def test_declared_large_upload_is_refused_before_form_parsing(monkeypatch, url):
    def parse_form(request):
        pytest.fail("Oversize upload reached form parsing.")

    monkeypatch.setattr(HttpRequest, "_load_post_and_files", parse_form)
    client = Client(enforce_csrf_checks=True)
    client.cookies["csrftoken"] = "a" * 32
    response = client.post(url, {}, CONTENT_LENGTH=str(4 * 1024 * 1024))
    assert response.status_code == 400
    assert b"CSV exceeds the 2 MiB limit." in response.content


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
def test_ui_flow_and_safe_csv_export(operator):
    client = Client(enforce_csrf_checks=True)

    def submit(page, url, data, *, action=None, field=None, follow=False):
        assert page.status_code == 200
        for attrs, content in re.findall(r"<form\b([^>]*)>(.*?)</form>", page.content.decode(), flags=re.S):
            target = re.search(r'\baction="([^"]*)"', attrs)
            if (target.group(1) if target else "") != (action or ""):
                continue
            if field and f'name="{field}"' not in content:
                continue
            token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', content)
            assert token is not None
            return client.post(url, {**data, "csrfmiddlewaretoken": token.group(1)}, follow=follow)
        pytest.fail("Expected a form for this step.")

    login = client.get("/", follow=True)
    assert login.redirect_chain == [("/login/?next=/", 302)]
    credentials = {"username": operator.username, "password": "local-test-passphrase", "next": "/"}
    assert submit(login, reverse("login"), credentials).status_code == 302
    imports_url = reverse("imports")
    content = CSV + b"invalid,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,bad,30,open\n"
    imports = client.get(imports_url)
    response = submit(imports, imports_url, {"file": SimpleUploadedFile("cases.csv", content)}, follow=True)
    assert response.status_code == 200
    assert b"cases.csv" in response.content
    assert b"1 accepted" in response.content and b"1 rejected" in response.content
    assert b"invalid_impact" in response.content
    retry = submit(imports, imports_url, {"file": SimpleUploadedFile("cases.csv", content)}, follow=True)
    assert retry.redirect_chain == response.redirect_chain
    assert b"=case" in client.get("/").content

    simulations_url = reverse("simulations")
    simulation = submit(client.get(simulations_url), simulations_url, {
        "as_of": "2026-01-02T09:00", "capacity": 30, "days": 1,
    }, follow=True)
    assert simulation.status_code == 200
    assert b"FIFO" in simulation.content and b"Weighted" in simulation.content
    run_id = simulation.resolver_match.kwargs["pk"]
    day_url = reverse("day-planning", args=[run_id])
    assert day_url.encode() in simulation.content
    day = client.get(day_url, {"capacity": 29})
    assert day.status_code == 200
    assert b"Alternative capacity" in day.content
    assert [scenario["plans"][2].impact for scenario in day.context["scenarios"]] == [70, 0]
    exported = client.get(reverse("export", args=[run_id]))
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.content.decode())))
    assert rows[0]["external_id"] == "'=case"
    assert rows[0]["estimated_effort_minutes"] == "30"

    publish_url = reverse("publish-queue", args=[run_id])
    published = submit(simulation, publish_url, {"policy": "weighted", "day": 1}, action=publish_url, follow=True)
    assert published.status_code == 200
    item = published.context["page_obj"][0]
    action_url = reverse("work-item-action", args=[item.pk])
    assert client.post(action_url, {"action": "claim"}).status_code == 403
    claimed = submit(published, action_url, {"action": "claim"}, action=action_url, follow=True)
    completed = submit(claimed, action_url, {"action": "complete", "actual_minutes": 24},
                       action=action_url, field="actual_minutes", follow=True)
    assert completed.status_code == 200
    assert completed.context["summary"]["completed"] == 1
    assert completed.context["summary"]["actual"] == 24
    closed = client.get("/", {"status": "closed"})
    assert b"=case" in closed.content
    logout_url = reverse("logout")
    assert submit(closed, logout_url, {}, action=logout_url).status_code == 302
    assert client.get("/").status_code == 302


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
