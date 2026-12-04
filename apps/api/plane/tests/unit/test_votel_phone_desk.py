# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from plane.db.models import Project, ProjectMember, User, WorkspaceMember
from plane.sales.models import Activity, Contact, Deal, PhoneCall, PhoneSeat

pytestmark = [pytest.mark.unit, pytest.mark.django_db]
READ = {"HTTP_AUTHORIZATION": "Bearer test-read"}
WRITE = {"HTTP_AUTHORIZATION": "Bearer test-write"}


@pytest.fixture
def team(workspace, create_user, client, monkeypatch):
    monkeypatch.setenv("VOTEL_WORKSPACE_SLUG", workspace.slug)
    monkeypatch.setenv("VOTEL_ROUTING_TOKEN", "test-read")
    monkeypatch.setenv("VOTEL_INTAKE_TOKEN", "test-write")
    call_command("setup_team_desk", workspace=workspace.slug, owner=create_user.email)
    project = Project.objects.get(workspace=workspace, external_id="sales")
    second = User.objects.create(username="second-rep", email="other@example.org", first_name="Second", last_name="Rep")
    WorkspaceMember.objects.create(workspace=workspace, member=second, role=15)
    ProjectMember.objects.create(workspace=workspace, project=project, member=second, role=15)
    client.force_login(create_user)
    return project, create_user, second


def provision(client, project, user, number):
    membership = WorkspaceMember.objects.get(workspace=project.workspace, member=user)
    return client.post(reverse("votel-desk"), {"action": "provision", "member": membership.pk, "phone": number})


def route(client, call_id):
    return client.get(reverse("votel-availability"), {"call_id": call_id}, **READ).json()


def report(client, **fields):
    return client.post(reverse("votel-calls"), fields, content_type="application/json", **WRITE)


def test_roster_privacy_and_member_controls(team, client):
    project, owner, second = team
    url = reverse("votel-desk")
    assert b"Phone desk" in client.get(reverse("sales-home", args=[project.workspace.slug])).content
    assert client.get(url).content.count(b">Off<") == 2
    assert provision(client, project, owner, "+12025550111").status_code == 302
    assert client.post(url, {"action": "on", "hours": "1"}).status_code == 302
    client.force_login(second)
    page = client.get(url)
    assert b"Second Rep" in page.content and b">On<" in page.content
    assert b"+12025550111" not in page.content and b"Save destination" not in page.content
    assert provision(client, project, owner, "+12025550112").status_code == 403
    assert client.post(url, {"action": "on", "member": str(owner.pk)}).status_code == 400
    assert route(client, "still-owner")["rep_email"] == owner.email
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(owner)
    response = secure.post(url, {"action": "off"})
    assert "csrf_failure.html" in [t.name for t in response.templates]
    assert route(client, "csrf-unchanged")["rep_email"] == owner.email
    WorkspaceMember.objects.filter(member=second).update(is_active=False)
    assert client.get(url).status_code == 403
    client.logout()
    assert client.get(url).status_code == 403


def test_rotation_expiry_and_sticky_retries(team, client):
    project, owner, second = team
    url = reverse("votel-desk")
    assert route(client, "initial") == {"available": False}
    for rep, num in [(owner, "+12025550111"), (second, "+12025550112")]:
        assert provision(client, project, rep, num).status_code == 302
    for rep in (owner, second):
        client.force_login(rep)
        assert client.post(url, {"action": "on", "hours": "2"}).status_code == 302
    assert route(client, "first")["rep_email"] == owner.email
    assert route(client, "first")["rep_email"] == owner.email
    assert route(client, "second")["rep_email"] == second.email
    assert route(client, "third")["rep_email"] == owner.email
    assert route(client, "initial") == {"available": False}
    assert client.post(url, {"action": "off"}).status_code == 302
    assert route(client, "second") == {"available": False}
    PhoneSeat.objects.filter(membership__member=owner).update(available_until=timezone.now() - timedelta(seconds=1))
    assert route(client, "fourth") == {"available": False}


def test_qualified_call_logged_once_with_followup(team, client):
    project, owner, second = team
    details = dict(
        call_id="provider-123",
        outcome="qualified",
        name="Pat",
        company="Demo Co",
        email="pat@example.org",
        service="Phone assistant",
        need="Capture missed calls",
        role="Owner",
        timeline="This month",
        budget="Undecided",
        follow_up=True,
        callback_time="Tuesday morning",
        rep_email=second.email,
    )
    assert report(client, **details).status_code == 201
    deal = Deal.objects.get()
    deal.stage = Deal.Stage.PROPOSAL
    deal.save(update_fields=["stage"])
    response = report(client, **details)
    assert response.status_code == 200
    assert (Deal.objects.count(), Contact.objects.count(), Activity.objects.count()) == (1, 1, 2)
    assert Activity.objects.get(kind="Task").owner == owner.email
    assert "Tuesday morning" in Activity.objects.get(kind="Call").notes
    deal.refresh_from_db()
    assert deal.stage == Deal.Stage.PROPOSAL
    assert route(client, "provider-123") == {"available": False}


def test_incomplete_opt_out_and_transfer(team, client):
    for call_id, outcome, consent in [
        ("missing", "qualified", False),
        ("short", "missed", False),
        ("handoff", "transferred", False),
    ]:
        assert (
            report(client, call_id=call_id, outcome=outcome, follow_up=consent, phone="+12025550123").status_code == 201
        )
    assert Deal.objects.count() == 0
    assert Activity.objects.filter(kind="Call").count() == 3
    assert (
        list(Activity.objects.filter(kind="Task").values_list("subject", flat=True))
        == ["Review inbound call internally"] * 2
    )


def test_machine_auth_validation_and_scope(team, client, monkeypatch):
    url = reverse("votel-calls")
    lookup = reverse("votel-availability")
    assert client.get(lookup, {"call_id": "invalid-token"}, **WRITE).status_code == 401
    assert client.post(url, {}, content_type="application/json", **READ).status_code == 401
    assert client.get(lookup, **READ).status_code == 400
    assert client.get(lookup, {"call_id": "{{call.id}}"}, **READ).status_code == 400
    for bad in (
        {"follow_up": "no"},
        {"name": {"unexpected": "object"}},
        {"call_id": "{{call.id}}"},
        {"outcome": "wrong"},
    ):
        payload = {"call_id": "test", "outcome": "missed", **bad}
        assert report(client, **payload).status_code == 400
    monkeypatch.setenv("VOTEL_WORKSPACE_SLUG", "absent")
    assert client.get(lookup, {"call_id": "other-tenant"}, **READ).status_code == 503
    assert report(client, call_id="x", outcome="qualified").status_code == 503
    assert not PhoneCall.objects.exists()


def test_verified_workspace_staff_can_see_roster_without_sales_access(team, client, monkeypatch):
    project, owner, second = team
    ProjectMember.objects.filter(project=project, member=second).update(is_active=False)
    monkeypatch.setenv("VOTEL_STAFF_DOMAIN", "example.org")
    client.force_login(second)
    assert client.get(reverse("votel-desk")).status_code == 403
    User.objects.filter(pk=second.pk).update(is_email_verified=True)
    client.force_login(owner)
    assert provision(client, project, second, "+12025550112").status_code == 302
    client.force_login(second)
    page = client.get(reverse("votel-desk"))
    assert page.status_code == 200 and b"Second Rep" in page.content
    assert client.post(reverse("votel-desk"), {"action": "on"}).status_code == 302
    assert route(client, "staff")["rep_email"] == second.email
    assert client.get(reverse("sales-home", args=[project.workspace.slug])).status_code == 403
    WorkspaceMember.objects.filter(workspace=project.workspace, member=second).update(role=5)
    assert client.get(reverse("votel-desk")).status_code == 403
    assert route(client, "staff") == {"available": False}


@pytest.mark.django_db(transaction=True)
def test_concurrent_delivery_creates_one_call_activity(team):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connections

    barrier = Barrier(2)

    def deliver():
        try:
            barrier.wait(timeout=10)
            response = report(Client(), call_id="simultaneous", outcome="missed", follow_up=False)
            return response.status_code, response.json()["activity_id"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: deliver(), range(2)))
    assert sorted(status for status, _ in replies) == [200, 201]
    assert len({activity for _, activity in replies}) == 1
    assert Activity.objects.count() == 2


def test_sip_provider_id_round_trip(team, client):
    url = reverse("votel-availability")
    call_id = "Scalz+" + "a" * 200 + "/12@voice.example.org"
    assert client.post(url, {"call_id": call_id}, content_type="application/json", **READ).json() == {
        "available": False
    }
    assert route(client, call_id) == {"available": False}
    assert report(client, call_id=call_id, outcome="missed").status_code == 201
    assert PhoneCall.objects.get().call_id == call_id
    assert report(client, call_id=call_id, outcome="missed").status_code == 200
    assert Activity.objects.filter(kind="Call").count() == 1
    assert client.post(url, {"call_id": []}, content_type="application/json", **READ).status_code == 400


@pytest.mark.parametrize("value,expected", [("false", False), ("true", True)])
def test_interpolated_consent_keeps_its_boolean_meaning(team, client, value, expected):
    response = report(client, call_id="flat-webhook", outcome="incomplete", phone="+12025550111", follow_up=value)
    assert response.status_code == 201
    assert Activity.objects.filter(subject="Follow up with caller").exists() is expected
    assert Activity.objects.filter(subject="Review inbound call internally").exists() is not expected
    assert Activity.objects.get(kind="Call").notes.endswith("Yes" if expected else "No")
