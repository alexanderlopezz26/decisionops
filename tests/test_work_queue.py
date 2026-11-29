from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier

import pytest
from django.db import connections
from django.test import Client
from django.urls import reverse

from operations.ingestion import import_csv
from operations.models import AuditEvent, Case
from operations.simulation import compare_backlog

REFERENCE = datetime(2026, 1, 2, 9, tzinfo=timezone.utc)
CSV = (
    b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
    b"first,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,40,30,open\n"
    b"second,review,2026-01-01T10:00:00Z,2026-01-03T09:00:00Z,80,30,open\n"
)


@pytest.fixture
def scenario(django_user_model):
    operator = django_user_model.objects.create_user(username="operator")
    colleague = django_user_model.objects.create_user(username="colleague")
    import_csv(CSV, "demo.csv", operator)
    comparison = compare_backlog(as_of=REFERENCE, days=2, capacity=30, actor=operator)
    return operator, colleague, comparison


def publish(client, comparison, day=1, policy="fifo"):
    return client.post(reverse("publish-queue", args=[comparison.pk]), {"policy": policy, "day": day})


@pytest.mark.django_db
def test_publish_only_chosen_day_and_policy_once(client, scenario):
    operator, _, comparison = scenario
    assert publish(client, comparison).status_code == 302
    client.force_login(operator)
    assert publish(client, comparison, day=3).status_code == 400
    Case.objects.filter(external_id="first").update(estimated_effort_minutes=40)
    first = publish(client, comparison)
    assert first.status_code == 302
    assert first.url == publish(client, comparison).url
    assert publish(client, comparison, policy="weighted").status_code == 409
    page = client.get(first.url)
    assert b"first" in page.content and b"second" not in page.content
    assert page.context["page_obj"][0].planned_minutes == 30
    assert AuditEvent.objects.filter(action="publish_queue").count() == 1


@pytest.mark.django_db
def test_claim_release_complete_and_exclude_closed_case(client, scenario):
    operator, colleague, comparison = scenario
    client.force_login(operator)
    queue_url = publish(client, comparison).url
    page = client.get(queue_url)
    item = page.context["page_obj"][0]
    url = reverse("work-item-action", args=[item.pk])
    assert client.get(url).status_code == 405
    assert client.post(url, {"action": "claim"}).status_code == 302
    assert client.post(url, {"action": "release"}).status_code == 302
    assert client.post(url, {"action": "claim"}).status_code == 302
    client.force_login(colleague)
    assert client.post(url, {"action": "claim"}).status_code == 409
    assert client.post(url, {"action": "complete", "actual_minutes": 24}).status_code == 409
    client.force_login(operator)
    assert client.post(url, {"action": "complete", "actual_minutes": 0}).status_code == 400
    assert client.post(url, {"action": "complete", "actual_minutes": 24}).status_code == 302
    assert client.post(url, {"action": "complete", "actual_minutes": 24}).status_code == 409
    assert Case.objects.get(external_id="first").status == Case.Status.CLOSED
    assert comparison.runs.first().metrics["processed"] == 2
    queue_page = client.get(queue_url)
    assert queue_page.context["summary"]["actual"] == 24
    assert [(label, case_id) for _, label, case_id in queue_page.context["activity"]] == [
        ("Completed case", "first"), ("Took case", "first"), ("Returned case", "first"),
        ("Took case", "first"), ("Published queue", None),
    ]
    assert client.get(reverse("work-queues")).context["page_obj"][0].completed == 1
    assert AuditEvent.objects.filter(action="complete_work_item", actor=operator).count() == 1
    new = compare_backlog(as_of=REFERENCE, days=2, capacity=30, actor=operator)
    assert list(new.input_snapshot) == ["second"]


@pytest.mark.django_db
def test_deferral_frees_case_for_a_later_plan(client, scenario):
    operator, _, comparison = scenario
    client.force_login(operator)
    queue = publish(client, comparison).url
    item = client.get(queue).context["page_obj"][0]
    new = compare_backlog(as_of=REFERENCE, days=2, capacity=30, actor=operator)
    assert publish(client, new).status_code == 409
    url = reverse("work-item-action", args=[item.pk])
    assert client.post(url, {"action": "defer"}).status_code == 400
    assert client.post(url, {"action": "defer", "reason": "Waiting for a document"}).status_code == 302
    assert b"Waiting for a document" in client.get(queue).content
    assert publish(client, new).status_code == 302


@pytest.mark.django_db
def test_partial_publish_and_csrf(client, scenario):
    operator, _, comparison = scenario
    client.force_login(operator)
    old = publish(client, comparison)
    item = client.get(old.url).context["page_obj"][0]
    secured = Client(enforce_csrf_checks=True)
    secured.force_login(operator)
    assert secured.post(reverse("work-item-action", args=[item.pk]), {"action": "claim"}).status_code == 403
    new = compare_backlog(as_of=REFERENCE, days=1, capacity=60, actor=operator)
    response = publish(client, new)
    assert response.status_code == 302
    page = client.get(response.url)
    assert page.context["queue"].excluded_count == 1
    assert [item.case.external_id for item in page.context["page_obj"]] == ["second"]


@pytest.mark.django_db(transaction=True)
def test_concurrent_publish_and_claim(scenario):
    operator, colleague, comparison = scenario
    new = compare_backlog(as_of=REFERENCE, days=2, capacity=30, actor=operator)

    def race(post):
        barrier = Barrier(2, timeout=10)

        def submit(value):
            user, plan = value
            try:
                client = Client()
                client.force_login(user)
                barrier.wait()
                return post(client, plan)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(submit, [(operator, comparison), (colleague, new)]))
        assert sorted(response.status_code for response in responses) == [302, 409]
        return next(response.url for response in responses if response.status_code == 302)

    url = race(publish)
    client = Client()
    client.force_login(operator)
    item = client.get(url).context["page_obj"][0]
    race(lambda client, _: client.post(reverse("work-item-action", args=[item.pk]), {"action": "claim"}))
    assert AuditEvent.objects.filter(action="publish_queue").count() == 1
    assert AuditEvent.objects.filter(action="claim_work_item").count() == 1
