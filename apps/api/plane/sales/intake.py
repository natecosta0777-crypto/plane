# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Inbound endpoints that let an upstream system write into the sales desk.

Every endpoint is idempotent: the sender may retry the same event as often as it
likes and the desk will record it once. Stripe is deduplicated on its own object
id, leads and events on the identifier the sender supplies.
"""

import hashlib
import hmac
import json
import os
import time
from decimal import Decimal, InvalidOperation
from secrets import compare_digest

from django import forms
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Account, Activity, Contact, Deal, Order
from .phone import configured_project, has_token, json_object
from .views import accessible_members

MAX_BODY = 65536
SIGNATURE_TOLERANCE = 300

# An upstream pipeline carries more stages than the desk does. The tag decides the
# stage; the tag itself is kept on the deal so the reason is never lost.
STAGE_BY_TAG = {
    "call-no-answer": Deal.Stage.CONTACTED,
    "call-voicemail": Deal.Stage.CONTACTED,
    "no-response": Deal.Stage.CONTACTED,
    "interested": Deal.Stage.CONTACTED,
    "needs-info": Deal.Stage.CONTACTED,
    "price-objection": Deal.Stage.CONTACTED,
    "not-now": Deal.Stage.CONTACTED,
    "booking-created": Deal.Stage.BOOKED,
    "booked": Deal.Stage.BOOKED,
    "booking-rescheduled": Deal.Stage.BOOKED,
    "booking-held": Deal.Stage.HELD,
    "held": Deal.Stage.HELD,
    "booking-no-show": Deal.Stage.BOOKED,
    "booking-cancelled": Deal.Stage.BOOKED,
    "proposal-sent": Deal.Stage.PROPOSAL,
    "checkout-sent": Deal.Stage.PROPOSAL,
    "won": Deal.Stage.WON,
    "purchase": Deal.Stage.WON,
    "lost": Deal.Stage.LOST,
    "not-a-fit": Deal.Stage.LOST,
    "stop": Deal.Stage.LOST,
}

# Won and lost are terminal. Everything else runs in this order, and a deal only
# ever moves along it: a late event must not drag a deal back to an earlier stage.
PROGRESSION = [
    Deal.Stage.ASSIGNED,
    Deal.Stage.CONTACTED,
    Deal.Stage.BOOKED,
    Deal.Stage.HELD,
    Deal.Stage.PROPOSAL,
]
CLOSED = {Deal.Stage.WON, Deal.Stage.LOST}


def advances(current, proposed):
    """True when a deal may move from current to proposed."""
    if proposed is None or proposed == current or current in CLOSED:
        return False
    if proposed in CLOSED:
        return True
    return PROGRESSION.index(proposed) > PROGRESSION.index(current)


def desk_owner(project, preferred=""):
    """The member who should own inbound work: the named rep, else the lead, else any admin."""
    members = accessible_members(project)
    owner = members.filter(member__email__iexact=preferred).first() if preferred else None
    if owner is None:
        owner = members.filter(member_id=project.project_lead_id).first() or members.order_by("-role", "pk").first()
    return owner.member.email if owner else ""


def find_or_create_account(project, company, source, email=""):
    """Match an existing account before making another. A known contact wins over a name."""
    if email:
        contact = Contact.objects.filter(account__project=project, email__iexact=email).order_by("pk").first()
        if contact:
            return contact.account
    name = " ".join((company or "").split()).rstrip(" .,") or (email.split("@")[0] if email else "")
    if not name:
        return None
    name = name[:200]
    existing = Account.objects.filter(project=project, name__iexact=name).order_by("pk").first()
    if existing:
        return existing
    account, _ = Account.objects.get_or_create(project=project, name=name, defaults={"source": source[:120]})
    return account


def find_or_create_contact(account, name, email, phone, role=""):
    """Match on phone first, then email. Names are never a matching key."""
    contacts = Contact.objects.filter(account=account)
    contact = None
    if phone:
        contact = contacts.filter(phone=phone).order_by("pk").first()
    if contact is None and email:
        contact = contacts.filter(email__iexact=email).order_by("pk").first()
    if contact is None and (name or email or phone):
        contact = Contact.objects.create(
            account=account, name=(name or email or phone)[:200], email=email, phone=phone, job_title=role[:120]
        )
    return contact


class LeadReport(forms.Form):
    external_id = forms.CharField(max_length=120)
    source = forms.CharField(max_length=120)
    name = forms.CharField(max_length=200, required=False)
    company = forms.CharField(max_length=200, required=False)
    email = forms.EmailField(required=False)
    phone = forms.CharField(max_length=60, required=False)
    role = forms.CharField(max_length=120, required=False)
    service = forms.CharField(max_length=150, required=False)
    tag = forms.CharField(max_length=60, required=False)
    owner = forms.EmailField(required=False)
    notes = forms.CharField(max_length=3000, required=False)


@never_cache
@csrf_exempt
@require_POST
@transaction.atomic
def receive_lead(request):
    """Create a lead from a form, chat, email or text. Replays return the original deal."""
    if not has_token(request, "VOTEL_INTAKE_TOKEN"):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    payload = json_object(request)
    if isinstance(payload, JsonResponse):
        return payload
    form = LeadReport(payload)
    if any(not isinstance(payload.get(key, ""), str) for key in form.fields) or not form.is_valid():
        return JsonResponse({"error": "Invalid lead fields", "fields": list(form.errors)}, status=400)
    data = form.cleaned_data
    if not (data["email"] or data["phone"]):
        return JsonResponse({"error": "A lead needs an email or a phone number"}, status=400)

    project = configured_project(lock=True)
    if not project:
        return JsonResponse({"error": "Sales Desk unavailable"}, status=503)

    existing = Deal.objects.filter(account__project=project, external_id=data["external_id"]).first()
    if existing:
        return JsonResponse({"saved": True, "deal_id": existing.pk, "replay": True})

    owner = desk_owner(project, data["owner"])
    if not owner:
        transaction.set_rollback(True)
        return JsonResponse({"error": "Sales Desk has no active owner"}, status=503)

    account = find_or_create_account(project, data["company"], data["source"], data["email"])
    if account is None:
        return JsonResponse({"error": "A lead needs a company name or an email"}, status=400)
    contact = find_or_create_contact(account, data["name"], data["email"], data["phone"], data["role"])

    today = timezone.localdate()
    stage = STAGE_BY_TAG.get(data["tag"], Deal.Stage.ASSIGNED)
    deal = Deal.objects.create(
        account=account,
        contact=contact,
        name=f"{account.name} · {data['service'] or data['source']}"[:200],
        owner=owner,
        stage=stage,
        sub_stage=data["tag"],
        external_id=data["external_id"],
        stage_changed_on=today,
        service=data["service"],
        value_usd=0,
        next_step=f"Follow up on the {data['source']} enquiry"[:250],
        follow_up=today,
    )
    Activity.objects.create(
        account=account,
        deal=deal,
        kind="Task",
        owner=owner,
        due=today,
        subject=f"New lead from {data['source']}"[:200],
        notes=data["notes"],
    )
    return JsonResponse({"saved": True, "deal_id": deal.pk}, status=201)


class EventReport(forms.Form):
    external_id = forms.CharField(max_length=120)
    event_id = forms.CharField(max_length=120)
    tag = forms.CharField(max_length=60, required=False)
    kind = forms.ChoiceField(choices=[(v, v) for v in ("Call", "Email", "Meeting", "Audit", "Task")], required=False)
    subject = forms.CharField(max_length=200, required=False)
    notes = forms.CharField(max_length=3000, required=False)


@never_cache
@csrf_exempt
@require_POST
@transaction.atomic
def receive_event(request):
    """Move an existing deal and log what happened to it. Replays change nothing."""
    if not has_token(request, "VOTEL_INTAKE_TOKEN"):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    payload = json_object(request)
    if isinstance(payload, JsonResponse):
        return payload
    form = EventReport(payload)
    if any(not isinstance(payload.get(key, ""), str) for key in form.fields) or not form.is_valid():
        return JsonResponse({"error": "Invalid event fields", "fields": list(form.errors)}, status=400)
    data = form.cleaned_data

    project = configured_project(lock=True)
    if not project:
        return JsonResponse({"error": "Sales Desk unavailable"}, status=503)
    deal = Deal.objects.select_for_update().filter(account__project=project, external_id=data["external_id"]).first()
    if deal is None:
        return JsonResponse({"error": "No deal with that external_id"}, status=404)

    if Activity.objects.filter(external_event_id=data["event_id"]).exists():
        return JsonResponse({"saved": True, "deal_id": deal.pk, "replay": True})

    today = timezone.localdate()
    stage = STAGE_BY_TAG.get(data["tag"])
    moved = advances(deal.stage, stage)
    if moved:
        deal.stage, deal.sub_stage, deal.stage_changed_on = stage, data["tag"], today
        deal.save(update_fields=["stage", "sub_stage", "stage_changed_on"])
    elif data["tag"] and data["tag"] != deal.sub_stage:
        deal.sub_stage = data["tag"]
        deal.save(update_fields=["sub_stage"])

    Activity.objects.create(
        account=deal.account,
        deal=deal,
        kind=data["kind"] or "Task",
        owner=deal.owner,
        due=today,
        completed=bool(data["kind"]),
        subject=(data["subject"] or f"Update from upstream · {data['tag'] or 'no tag'}")[:200],
        notes=data["notes"],
        external_event_id=data["event_id"],
    )
    return JsonResponse({"saved": True, "deal_id": deal.pk, "stage": deal.stage, "moved": moved})


def stripe_signed(body, header, secret):
    """Verify Stripe's signature header without pulling in the Stripe SDK."""
    parts = dict(piece.split("=", 1) for piece in header.split(",") if "=" in piece)
    stamp, signature = parts.get("t", ""), parts.get("v1", "")
    if not stamp or not signature:
        return False
    try:
        if abs(time.time() - int(stamp)) > SIGNATURE_TOLERANCE:
            return False
    except ValueError:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return compare_digest(expected, signature)


def money(amount):
    """Stripe counts in the currency's smallest unit."""
    try:
        return (Decimal(int(amount)) / 100).quantize(Decimal("0.01"))
    except (TypeError, ValueError, InvalidOperation):
        return None


def order_kind(account, subscription):
    """A repeat charge on a plan is a renewal; a fresh purchase by a paying client is an upsell."""
    paid = Order.objects.filter(account=account, status=Order.Status.PAID)
    if subscription and paid.filter(subscription_ref=subscription).exists():
        return Order.Kind.RENEWAL
    return Order.Kind.UPSELL if paid.exists() else Order.Kind.NEW


PAID_EVENTS = {"checkout.session.completed", "invoice.paid", "invoice.payment_succeeded"}
FAILED_EVENTS = {"invoice.payment_failed", "checkout.session.async_payment_failed"}
REFUND_EVENTS = {"charge.refunded"}


@never_cache
@csrf_exempt
@require_POST
@transaction.atomic
def receive_payment(request):
    """Record a Stripe payment against an order. Money is never typed by hand."""
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    if not secret:
        return JsonResponse({"error": "Payments not configured"}, status=503)
    body = request.body
    if len(body) > MAX_BODY:
        return JsonResponse({"error": "Payload too large"}, status=413)
    if not stripe_signed(body, request.headers.get("Stripe-Signature", ""), secret):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "Expected a JSON object"}, status=400)

    event = payload.get("type", "")
    obj = (payload.get("data") or {}).get("object") or {}
    if not isinstance(obj, dict):
        return JsonResponse({"error": "Unexpected payload"}, status=400)
    # Stripe sends test-mode events to the same endpoint. Acknowledge them so the
    # dashboard shows a healthy webhook, but never let one become real revenue.
    if not payload.get("livemode", False):
        return JsonResponse({"ignored": event, "reason": "test mode"})
    if event not in PAID_EVENTS | FAILED_EVENTS | REFUND_EVENTS:
        return JsonResponse({"ignored": event})

    reference = str(obj.get("id") or "")[:120]
    if not reference:
        return JsonResponse({"error": "Event has no object id"}, status=400)

    project = configured_project(lock=True)
    if not project:
        return JsonResponse({"error": "Sales Desk unavailable"}, status=503)

    order = Order.objects.select_for_update().filter(account__project=project, reference=reference).first()
    today = timezone.localdate()

    if order is None:
        if event in REFUND_EVENTS or event in FAILED_EVENTS:
            return JsonResponse({"ignored": event, "reason": "no matching order"})
        email = obj.get("customer_email") or (obj.get("customer_details") or {}).get("email") or ""
        amount = money(obj.get("amount_total") or obj.get("amount_paid") or obj.get("amount_due") or 0)
        if amount is None:
            return JsonResponse({"error": "Unreadable amount"}, status=400)
        account = find_or_create_account(project, (obj.get("customer_details") or {}).get("name", ""), "Stripe", email)
        if account is None:
            return JsonResponse({"error": "Payment has no customer to attribute"}, status=400)
        subscription = str(obj.get("subscription") or "")[:120]
        order = Order(
            account=account,
            name=f"Stripe payment {reference}"[:200],
            kind=order_kind(account, subscription),
            status=Order.Status.PAID,
            amount=amount,
            currency=str(obj.get("currency") or "usd")[:3].lower(),
            ordered_on=today,
            paid_on=today,
            reference=reference,
            subscription_ref=subscription,
            notes=f"Created from Stripe event {payload.get('id', '')}",
        )
        try:
            with transaction.atomic():
                order.save()
        except IntegrityError:
            # Two deliveries of the same event raced each other; the first one won.
            existing = Order.objects.filter(account__project=project, reference=reference).first()
            return JsonResponse({"saved": True, "order_id": existing.pk if existing else None, "replay": True})
        return JsonResponse({"saved": True, "order_id": order.pk, "created": True}, status=201)

    if event in PAID_EVENTS:
        status, paid_on = Order.Status.PAID, order.paid_on or today
    elif event in FAILED_EVENTS:
        status, paid_on = Order.Status.FAILED, order.paid_on
    else:
        status, paid_on = Order.Status.REFUNDED, order.paid_on
    if order.status == status:
        return JsonResponse({"saved": True, "order_id": order.pk, "replay": True})
    order.status, order.paid_on = status, paid_on
    order.save(update_fields=["status", "paid_on"])
    return JsonResponse({"saved": True, "order_id": order.pk, "status": order.status})
