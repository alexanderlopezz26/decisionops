import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import StringIO
from threading import Barrier

import pytest
from django.core.management import call_command
from django.db import connections
from django.test import Client
from django.urls import reverse

from operations.ingestion import import_csv
from operations.models import AuditEvent, Case, WorkItem, WorkQueue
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


@pytest.mark.django_db
def test_shared_capacity_blocks_distinct_cases_at_the_same_time(client, scenario, monkeypatch):
    operator, _, comparison = scenario
    monkeypatch.setattr("operations.work_queue.timezone.now", lambda: REFERENCE + timedelta(days=2))
    client.force_login(operator)
    first = publish(client, comparison)
    assert first.status_code == 302
    same_slot = compare_backlog(as_of=REFERENCE, days=1, capacity=30, actor=operator)
    denied = publish(client, same_slot, policy="weighted")
    assert denied.status_code == 409
    assert b"shared capacity" in denied.content
    assert not same_slot.work_queues.exists()
    assert publish(client, comparison).url == first.url
    optimized = client.post(reverse("publish-day-plan", args=[same_slot.pk]), {"objective": "maximum-impact"})
    assert optimized.status_code == 409
    assert b"shared capacity" in optimized.content
    assert same_slot.runs.count() == 3
    assert AuditEvent.objects.filter(action="publish_queue").count() == 1

    item = WorkQueue.objects.get(comparison=comparison).items.get()
    assert client.get(first.url).context["summary"]["overdue"] == 1
    action = reverse("work-item-action", args=[item.pk])
    assert client.post(action, {"action": "claim"}).status_code == 302
    assert client.post(action, {"action": "complete", "actual_minutes": 36}).status_code == 302
    assert publish(client, same_slot, policy="weighted").status_code == 409
    page = client.get(first.url)
    assert page.context["summary"]["effort_delta"] == 6
    assert page.context["summary"]["late"] == 1

    adjacent = compare_backlog(as_of=REFERENCE + timedelta(minutes=30), days=1, capacity=30, actor=operator)
    assert publish(client, adjacent, policy="weighted").status_code == 302
    assert list(WorkQueue.objects.get(comparison=adjacent).items.values_list("case__external_id", flat=True)) == ["second"]


@pytest.mark.django_db
def test_deferral_frees_shared_capacity_for_a_different_case(client, scenario):
    operator, _, comparison = scenario
    client.force_login(operator)
    first = publish(client, comparison)
    item = client.get(first.url).context["page_obj"][0]
    competing = compare_backlog(as_of=REFERENCE, days=2, capacity=30, actor=operator)
    assert publish(client, competing, policy="weighted").status_code == 409
    assert client.post(reverse("work-item-action", args=[item.pk]),
                       {"action": "defer", "reason": "Awaiting review"}).status_code == 302
    assert publish(client, competing, policy="weighted").status_code == 302


@pytest.mark.django_db
def test_completion_order_uses_the_same_completed_cases_across_queue_filters(client, scenario, monkeypatch):
    operator, _, _ = scenario
    client.force_login(operator)
    comparison = compare_backlog(as_of=REFERENCE, days=1, capacity=60, actor=operator)
    queue_url = publish(client, comparison).url
    page = client.get(queue_url)
    first, second = page.context["page_obj"]
    for position, item in enumerate((second, first), start=1):
        monkeypatch.setattr("operations.work_queue.timezone.now",
                            lambda: REFERENCE + timedelta(minutes=position * 30))
        action = reverse("work-item-action", args=[item.pk])
        assert client.post(action, {"action": "claim"}).status_code == 302
        assert client.post(action, {"action": "complete", "actual_minutes": 30}).status_code == 302
        if position == 1:
            assert client.get(queue_url).context["summary"]["reordered"] == 0
    page = client.get(queue_url)
    assert page.context["summary"]["reordered"] == 2
    assert [item.completion_order for item in page.context["page_obj"]] == [(1, 2), (2, 1)]
    assert b"Order 1 planned" in page.content
    assert client.get(queue_url, {"view": "available"}).context["summary"]["reordered"] == 2


@pytest.mark.django_db
def test_recovery_manifest_detects_a_change_even_when_row_counts_match(client, scenario):
    operator, _, comparison = scenario
    client.force_login(operator)
    queue = client.get(publish(client, comparison).url)
    item = queue.context["page_obj"][0]
    url = reverse("work-item-action", args=[item.pk])
    assert client.post(url, {"action": "claim"}).status_code == 302
    assert client.post(url, {"action": "complete", "actual_minutes": 24}).status_code == 302

    def manifest():
        output = StringIO()
        call_command("recovery_manifest", stdout=output)
        return output.getvalue()

    source = manifest()
    assert source == manifest()
    assert "first" not in source and "operator" not in source and "complete_work_item" not in source
    tables = json.loads(source)["tables"]
    assert tables["operations.case"]["rows"] == 2
    assert tables["operations.workitem"]["rows"] == 1
    assert tables["operations.auditevent"]["rows"] == 5
    WorkItem.objects.filter(pk=item.pk).update(actual_minutes=25)
    changed = json.loads(manifest())["tables"]
    assert changed["operations.workitem"]["rows"] == tables["operations.workitem"]["rows"]
    assert changed["operations.workitem"]["sha256"] != tables["operations.workitem"]["sha256"]
    assert changed["operations.case"] == tables["operations.case"]


@pytest.mark.django_db
def test_queue_views_find_actionable_work_and_keep_queue_totals(client, scenario):
    operator, colleague, _ = scenario
    extra = b"".join(
        f"extra-{index},review,2026-01-01T08:00:00Z,2026-01-03T09:00:00Z,40,1,open\n".encode()
        for index in range(24)
    )
    import_csv(CSV.splitlines(keepends=True)[0] + extra, "extra.csv", operator)
    comparison = compare_backlog(as_of=REFERENCE, days=1, capacity=84, actor=operator)
    client.force_login(colleague)
    url = publish(client, comparison).url
    baseline = client.get(url)
    assert [item.case.external_id for item in baseline.context["page_obj"]][-1] == "first"
    second_page = client.get(url, {"page": 2})
    last = second_page.context["page_obj"][0]
    assert last.case.external_id == "second"
    action_url = reverse("work-item-action", args=[last.pk])
    claimed = client.post(action_url, {"action": "claim", "page": "2"}, follow=True)
    assert claimed.context["page_obj"].number == 2
    assert b'name="page" value="2"' in second_page.content
    invalid = client.post(action_url, {"action": "complete", "actual_minutes": 0, "page": "2"})
    assert invalid.status_code == 400
    assert (url + "?page=2").encode() in invalid.content
    mine = client.get(url, {"view": "mine"})
    assert [item.case.external_id for item in mine.context["page_obj"]] == ["second"]
    assert mine.context["summary"]["total"] == 26
    assert b'aria-current="page"' in mine.content
    available = client.get(url, {"view": "available"})
    assert available.context["page_obj"].paginator.count == 25
    client.force_login(operator)
    assert b"No cases match this view." in client.get(url, {"view": "mine"}).content
    client.force_login(colleague)
    release = client.post(action_url, {"action": "release", "view": "mine"}, follow=True)
    assert release.redirect_chain == [(url + "?view=mine", 302)]
    assert b"Case returned to the queue." in release.content
    assert b"No cases match this view." in release.content
    final_available = client.post(action_url, {"action": "claim", "view": "available", "page": 2}, follow=True)
    assert final_available.context["queue_view"] == "available"
    assert final_available.context["page_obj"].number == 1
    assert final_available.context["page_obj"].paginator.count == 25


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("competing_policy", ["fifo", "weighted"])
def test_concurrent_publish_and_claim(scenario, competing_policy):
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

    assert comparison.runs.get(policy__name="fifo").items.get(day=1).external_id == "first"
    expected_case = "second" if competing_policy == "weighted" else "first"
    assert new.runs.get(policy__name=competing_policy).items.get(day=1).external_id == expected_case
    url = race(lambda client, plan: publish(client, plan, policy="fifo" if plan.pk == comparison.pk else competing_policy))
    client = Client()
    client.force_login(operator)
    item = client.get(url).context["page_obj"][0]
    race(lambda client, _: client.post(reverse("work-item-action", args=[item.pk]), {"action": "claim"}))
    assert AuditEvent.objects.filter(action="publish_queue").count() == 1
    assert AuditEvent.objects.filter(action="claim_work_item").count() == 1
