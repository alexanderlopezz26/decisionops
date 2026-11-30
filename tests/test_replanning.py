from datetime import datetime, timedelta, timezone

import pytest
from django.urls import reverse

from operations.ingestion import import_csv
from operations.models import AuditEvent, Case, SimulationRun, WorkItem, WorkQueue
from operations.replanning import _free_windows
from operations.simulation import compare_backlog

START = datetime(2026, 1, 2, 9, tzinfo=timezone.utc)


def at(minutes):
    return START + timedelta(minutes=minutes)


def test_free_windows_clip_merge_and_keep_adjacent_slots():
    assert _free_windows(at(0), at(120), [
        (at(90), at(150)), (at(10), at(30)), (at(-10), at(20)),
        (at(35), at(40)), (at(40), at(50)), (at(130), at(140)),
    ]) == [(at(30), at(35)), (at(50), at(90))]


@pytest.mark.django_db
def test_replan_previews_progress_without_changing_the_published_plan(client, django_user_model):
    operator = django_user_model.objects.create_user(username="operator")
    import_csv(
        b"external_id,category,created_at,due_at,impact,estimated_effort_minutes,status\n"
        b"A,review,2026-01-01T09:00:00Z,2026-01-02T10:20:00Z,20,20,open\n"
        b"B,review,2026-01-01T09:00:00Z,2026-01-02T10:20:00Z,30,20,open\n"
        b"C,review,2026-01-01T09:00:00Z,2026-01-02T09:15:00Z,40,20,open\n"
        b"D,review,2026-01-01T09:00:00Z,2026-01-02T10:20:00Z,90,20,open\n"
        b"E,review,2026-01-02T10:30:00Z,2026-01-02T10:50:00Z,100,30,open\n",
        "interruption.csv", operator,
    )
    client.force_login(operator)

    def publish(reference, capacity, policy):
        comparison = compare_backlog(as_of=reference, days=1, capacity=capacity, actor=operator)
        response = client.post(reverse("publish-queue", args=[comparison.pk]), {"day": 1, "policy": policy})
        assert response.status_code == 302
        return WorkQueue.objects.get(comparison=comparison), response.url

    queue, queue_url = publish(at(0), 120, "fifo")
    other, _ = publish(at(90), 30, "weighted")
    assert other.items.get().case.external_id == "E"
    items = {item.case.external_id: item for item in queue.items.select_related("case")}

    def transition(identifier, action, **fields):
        response = client.post(reverse("work-item-action", args=[items[identifier].pk]), {"action": action, **fields})
        assert response.status_code == 302

    transition("A", "claim")
    transition("A", "complete", actual_minutes=25)
    transition("B", "defer", reason="Interruption")
    transition("D", "defer", reason="Interruption")
    Case.objects.filter(external_id="D").update(estimated_effort_minutes=25)

    replan_url = reverse("replan-queue", args=[queue.pk])
    assert replan_url.encode() in client.get(queue_url).content
    assert client.get(replan_url).context["preview"] is None
    assert client.post(replan_url).status_code == 405

    def preview(strategy, resume="2026-01-02T09:10", **options):
        response = client.get(replan_url, {"resume": resume, "strategy": strategy, **options})
        assert response.status_code == 200
        return response

    before_items = list(WorkItem.objects.order_by("pk").values())
    before_counts = (AuditEvent.objects.count(), WorkQueue.objects.count(), SimulationRun.objects.count())
    result = preview("maximum-impact")
    data = result.context["preview"]
    rows = {row["item"].case.external_id: row for row in data["rows"]}
    assert data["free_minutes"] == 50
    assert (data["slot_start"], data["slot_end"], data["slot_capacity"]) == (at(60), at(90), 30)
    assert rows["A"]["disposition"] == "Completed"
    assert rows["A"]["item"].actual_minutes == 25
    assert rows["C"]["disposition"] == "Reservation retained"
    assert rows["C"]["sla"] == "Review retained work"
    assert rows["D"]["finish"] == at(85)
    assert rows["D"]["minutes"] == 25 and rows["D"]["item"].planned_minutes == 20
    assert rows["D"]["sla"] == "Projected late"
    assert rows["B"]["disposition"] == "Pending"
    assert rows["B"]["sla"] == "No finish proposed"
    assert b"Projected late" in result.content
    protected = preview("protect-deadlines")
    assert [item.ranked.case.external_id for item in protected.context["preview"]["plan"].selected] == ["B"]
    missed = next(row for row in protected.context["preview"]["rows"] if row["item"].case.external_id == "D")
    assert missed["sla"] == "No free slot before deadline"
    assert b"No free slot before deadline" in protected.content
    alternative = preview("maximum-impact", multi_window="on")
    data = alternative.context["preview"]
    assert (data["baseline"].impact, data["baseline"].minutes, data["baseline"].on_time) == (90, 25, 0)
    assert (data["plan"].impact, data["plan"].minutes, data["plan"].on_time) == (120, 45, 1)
    assert [(item.ranked.case.external_id, item.completed_at) for item in data["plan"].selected] == [
        ("B", at(40)), ("D", at(85)),
    ]
    assert b"Largest gap only:" in alternative.content and b"Multiple gaps:" in alternative.content
    protected = preview("protect-deadlines", multi_window="on").context["preview"]
    assert [item.ranked.case.external_id for item in protected["plan"].selected] == ["B"]
    assert preview("fifo", multi_window="on").context["form"].non_field_errors()
    assert preview("fifo", "2026-01-02T11:00").context["preview"]["slot_capacity"] == 0
    assert preview("fifo", "2026-01-02T11:01").context["form"].non_field_errors()
    assert "strategy" in preview("unknown").context["form"].errors
    assert list(WorkItem.objects.order_by("pk").values()) == before_items
    assert (AuditEvent.objects.count(), WorkQueue.objects.count(), SimulationRun.objects.count()) == before_counts

    Case.objects.filter(external_id="D").update(due_at=at(85))
    protected = preview("protect-deadlines", multi_window="on").context["preview"]
    assert (protected["baseline"].on_time, protected["plan"].on_time) == (1, 2)
    assert [(item.ranked.case.external_id, item.completed_at) for item in protected["plan"].selected] == [
        ("B", at(40)), ("D", at(85)),
    ]
    assert list(WorkItem.objects.order_by("pk").values()) == before_items
    assert (AuditEvent.objects.count(), WorkQueue.objects.count(), SimulationRun.objects.count()) == before_counts

    later, _ = publish(at(120), 25, "weighted")
    assert later.items.get().case.external_id == "D"
    data = preview("maximum-impact").context["preview"]
    row = next(row for row in data["rows"] if row["item"].case.external_id == "D")
    assert row["disposition"] == "Reserved in another queue"
    assert [item.ranked.case.external_id for item in data["plan"].selected] == ["B"]
    later_action = reverse("work-item-action", args=[later.items.get().pk])
    assert client.post(later_action, {"action": "claim"}).status_code == 302
    assert client.post(later_action, {"action": "complete", "actual_minutes": 24}).status_code == 302
    row = next(row for row in preview("fifo").context["preview"]["rows"] if row["item"].case.external_id == "D")
    assert row["disposition"] == "Case closed"

    # B fits exactly at the deadline in the smaller gap, even though the preview uses the later gap.
    Case.objects.filter(external_id="B").update(due_at=at(40))
    data = preview("protect-deadlines").context["preview"]
    row = next(row for row in data["rows"] if row["item"].case.external_id == "B")
    assert row["disposition"] == "Pending"
    assert row["sla"] == "No finish proposed"

    client.logout()
    assert client.get(replan_url).status_code == 302
