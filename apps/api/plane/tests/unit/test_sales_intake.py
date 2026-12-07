# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
import hmac
import json
import time

import pytest
from django.core.management import call_command
from django.urls import reverse

from plane.db.models import Project
from plane.sales.models import Account, Contact, Deal, Order

pytestmark = [pytest.mark.unit, pytest.mark.django_db]
AUTH = {"HTTP_AUTHORIZATION": "Bearer test-write", "content_type": "application/json"}
SECRET = "whsec_test"


@pytest.fixture
def desk(workspace, create_user, monkeypatch):
    monkeypatch.setenv("VOTEL_WORKSPACE_SLUG", workspace.slug)
    monkeypatch.setenv("VOTEL_INTAKE_TOKEN", "test-write")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    call_command("setup_team_desk", workspace=workspace.slug, owner=create_user.email)
    return Project.objects.get(workspace=workspace, external_id="sales")


def send(client, name, body):
    return client.post(reverse(name), json.dumps(body), **AUTH)


def stripe_post(client, event, obj, signed=True, stamp=None, livemode=True, event_id="evt_1"):
    body = json.dumps({"id": event_id, "type": event, "livemode": livemode, "data": {"object": obj}})
    stamp = stamp or str(int(time.time()))
    digest = hmac.new(SECRET.encode(), f"{stamp}.".encode() + body.encode(), hashlib.sha256).hexdigest()
    header = f"t={stamp},v1={digest if signed else 'deadbeef'}"
    return client.post(reverse("payments-stripe"), body, content_type="application/json", HTTP_STRIPE_SIGNATURE=header)


def test_a_form_lead_becomes_an_account_contact_and_deal(desk, client):
    response = send(
        client,
        "votel-leads",
        {
            "external_id": "form-1",
            "source": "website form",
            "name": "Phil Lelle",
            "company": "Brisa Pools",
            "email": "phil@brisa.test",
            "phone": "+13212318766",
            "service": "Website build",
            "tag": "interested",
        },
    )
    assert response.status_code == 201
    deal = Deal.objects.get(external_id="form-1")
    assert deal.stage == Deal.Stage.CONTACTED and deal.sub_stage == "interested"
    assert deal.account.name == "Brisa Pools"
    assert deal.contact.phone == "+13212318766"


def test_replaying_a_lead_does_not_duplicate_it(desk, client):
    body = {"external_id": "form-2", "source": "chat", "company": "Harmony Ridge", "email": "a@h.test"}
    first = send(client, "votel-leads", body)
    second = send(client, "votel-leads", body)
    assert first.status_code == 201 and second.status_code == 200
    assert second.json()["replay"] is True
    assert Deal.objects.filter(external_id="form-2").count() == 1


def test_a_lead_without_a_way_to_reply_is_rejected(desk, client):
    response = send(client, "votel-leads", {"external_id": "x", "source": "chat", "company": "No Contact Co"})
    assert response.status_code == 400
    assert Deal.objects.count() == 0


def test_an_event_moves_the_deal_forward_and_never_back(desk, client):
    send(client, "votel-leads", {"external_id": "d-1", "source": "form", "company": "Acme", "email": "a@acme.test"})
    forward = send(client, "votel-events", {"external_id": "d-1", "event_id": "e1", "tag": "booking-held"})
    assert forward.json()["stage"] == Deal.Stage.HELD

    backward = send(client, "votel-events", {"external_id": "d-1", "event_id": "e2", "tag": "interested"})
    assert backward.json()["moved"] is False
    assert Deal.objects.get(external_id="d-1").stage == Deal.Stage.HELD
    # the tag is still recorded even when the stage holds
    assert Deal.objects.get(external_id="d-1").sub_stage == "interested"


def test_replaying_an_event_is_ignored(desk, client):
    send(client, "votel-leads", {"external_id": "d-2", "source": "form", "company": "Beta", "email": "b@beta.test"})
    send(client, "votel-events", {"external_id": "d-2", "event_id": "same", "tag": "booked"})
    again = send(client, "votel-events", {"external_id": "d-2", "event_id": "same", "tag": "booked"})
    assert again.json()["replay"] is True


def test_an_unsigned_stripe_call_is_refused(desk, client):
    response = stripe_post(client, "checkout.session.completed", {"id": "cs_1", "amount_total": 150000}, signed=False)
    assert response.status_code == 401
    assert Order.objects.count() == 0


def test_a_stale_stripe_signature_is_refused(desk, client):
    old = str(int(time.time()) - 4000)
    response = stripe_post(client, "checkout.session.completed", {"id": "cs_2", "amount_total": 1000}, stamp=old)
    assert response.status_code == 401


def test_a_paid_checkout_creates_the_order(desk, client):
    response = stripe_post(
        client,
        "checkout.session.completed",
        {"id": "cs_3", "amount_total": 29700, "customer_details": {"email": "o@tree.test", "name": "Tree Co"}},
    )
    assert response.status_code == 201
    order = Order.objects.get(reference="cs_3")
    assert str(order.amount) == "297.00" and order.currency == "usd"
    assert order.status == Order.Status.PAID and order.kind == Order.Kind.NEW
    assert order.account.name == "Tree Co"


def test_a_second_payment_from_the_same_customer_is_an_upsell(desk, client):
    details = {"email": "o@tree.test", "name": "Tree Co"}
    for ref, total in (("cs_4", 10000), ("cs_5", 5000)):
        stripe_post(
            client, "checkout.session.completed", {"id": ref, "amount_total": total, "customer_details": details}
        )
    assert Order.objects.get(reference="cs_5").kind == Order.Kind.UPSELL
    assert Account.objects.filter(name="Tree Co").count() == 1


def test_replaying_a_payment_does_not_double_count(desk, client):
    obj = {"id": "cs_6", "amount_total": 10000, "customer_details": {"email": "d@x.test", "name": "Dup Co"}}
    stripe_post(client, "checkout.session.completed", obj)
    again = stripe_post(client, "checkout.session.completed", obj)
    assert again.json()["replay"] is True
    assert Order.objects.filter(reference="cs_6").count() == 1


def test_a_refund_marks_the_existing_order(desk, client):
    obj = {"id": "ch_1", "amount_total": 20000, "customer_details": {"email": "r@x.test", "name": "Refund Co"}}
    stripe_post(client, "checkout.session.completed", obj)
    stripe_post(client, "charge.refunded", {"id": "ch_1"})
    assert Order.objects.get(reference="ch_1").status == Order.Status.REFUNDED


def test_a_test_mode_payment_never_becomes_revenue(desk, client):
    response = stripe_post(
        client,
        "checkout.session.completed",
        {"id": "cs_test", "amount_total": 99900, "customer_details": {"email": "t@t.test", "name": "Test Co"}},
        livemode=False,
    )
    assert response.status_code == 200
    assert response.json()["reason"] == "test mode"
    assert Order.objects.count() == 0


def test_a_repeat_charge_on_a_plan_is_a_renewal_not_an_upsell(desk, client):
    details = {"email": "r@retainer.test", "name": "Retainer Co"}
    for ref, event_id in (("in_1", "evt_a"), ("in_2", "evt_b"), ("in_3", "evt_c")):
        stripe_post(
            client,
            "invoice.paid",
            {"id": ref, "amount_paid": 50000, "subscription": "sub_1", "customer_details": details},
            event_id=event_id,
        )
    kinds = list(Order.objects.order_by("pk").values_list("kind", flat=True))
    assert kinds == [Order.Kind.NEW, Order.Kind.RENEWAL, Order.Kind.RENEWAL]


def test_a_payment_in_another_currency_is_not_recorded_as_dollars(desk, client):
    stripe_post(
        client,
        "checkout.session.completed",
        {
            "id": "cs_cad",
            "amount_total": 10000,
            "currency": "cad",
            "customer_details": {"email": "c@cad.test", "name": "Cad Co"},
        },
    )
    order = Order.objects.get(reference="cs_cad")
    assert order.currency == "cad" and str(order.amount) == "100.00"


def test_an_unrelated_stripe_event_is_ignored(desk, client):
    response = stripe_post(client, "customer.created", {"id": "cus_1"})
    assert response.json()["ignored"] == "customer.created"
    assert Order.objects.count() == 0


def test_a_lead_matching_a_known_contact_reuses_the_account(desk, client):
    project = desk
    account = Account.objects.create(project=project, name="Existing Co")
    Contact.objects.create(account=account, name="Known", email="known@existing.test")
    send(
        client,
        "votel-leads",
        {"external_id": "form-9", "source": "email", "company": "Typo Co", "email": "known@existing.test"},
    )
    assert Deal.objects.get(external_id="form-9").account == account
    assert Account.objects.filter(project=project, name="Typo Co").count() == 0


def test_a_closed_deal_is_never_reopened_by_a_late_event(desk, client):
    send(client, "votel-leads", {"external_id": "d-3", "source": "form", "company": "Closed Co", "email": "c@c.test"})
    send(client, "votel-events", {"external_id": "d-3", "event_id": "w", "tag": "won"})
    assert Deal.objects.get(external_id="d-3").stage == Deal.Stage.WON

    late = send(client, "votel-events", {"external_id": "d-3", "event_id": "l", "tag": "lost"})
    assert late.json()["moved"] is False
    assert Deal.objects.get(external_id="d-3").stage == Deal.Stage.WON


def test_an_event_for_an_unknown_deal_is_a_404(desk, client):
    response = send(client, "votel-events", {"external_id": "nope", "event_id": "e"})
    assert response.status_code == 404


def test_a_company_name_that_differs_only_in_punctuation_reuses_the_account(desk, client):
    send(client, "votel-leads", {"external_id": "n-1", "source": "form", "company": "Tree Co", "email": "a@t.test"})
    send(client, "votel-leads", {"external_id": "n-2", "source": "form", "company": "tree co.", "email": "b@t.test"})
    assert Account.objects.filter(project=desk).count() == 1


def test_an_event_id_is_unique_across_the_desk(desk, client):
    for external_id in ("u-1", "u-2"):
        send(
            client,
            "votel-leads",
            {"external_id": external_id, "source": "form", "company": external_id, "email": f"{external_id}@u.test"},
        )
    send(client, "votel-events", {"external_id": "u-1", "event_id": "shared", "tag": "booked"})
    second = send(client, "votel-events", {"external_id": "u-2", "event_id": "shared", "tag": "booked"})
    assert second.json()["replay"] is True
