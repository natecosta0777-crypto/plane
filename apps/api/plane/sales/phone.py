# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import os
import re
from datetime import timedelta
from secrets import compare_digest

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_POST

from plane.db.models import Project, WorkspaceMember
from .models import Account, Activity, Contact, Deal, PhoneCall, PhoneSeat
from .views import SOURCE, accessible_members

E164 = re.compile(r"\+[1-9][0-9]{7,14}\Z")
CALL_ID = re.compile(r"\A(?!.*\{\{)(?!.*\}\})[!-~]{1,512}\Z")


def configured_project(lock=False):
    projects = Project.objects.select_for_update() if lock else Project.objects
    return projects.filter(
        workspace__slug=os.environ.get("VOTEL_WORKSPACE_SLUG", ""),
        external_source=SOURCE,
        external_id="sales",
        network=0,
        archived_at__isnull=True,
    ).first()


def phone_members(project):
    scope = Q(member_id__in=accessible_members(project).values("member_id"))
    domain = os.environ.get("VOTEL_STAFF_DOMAIN", "").strip().lower()
    if domain:
        scope |= Q(member__is_email_verified=True, member__email__iendswith=f"@{domain}")
    return WorkspaceMember.objects.filter(
        scope,
        workspace_id=project.workspace_id,
        is_active=True,
        role__gte=15,
        member__is_active=True,
        member__is_bot=False,
    )


def has_token(request, setting):
    token = os.environ.get(setting, "")
    value = request.headers.get("Authorization", "")
    return bool(token) and compare_digest(value.encode(), f"Bearer {token}".encode())


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@transaction.atomic
def phone_desk(request):
    project = configured_project(lock=request.method == "POST")
    if not project or not request.user.is_authenticated:
        raise PermissionDenied
    members = phone_members(project)
    membership = members.filter(member=request.user).first()
    if not membership:
        raise PermissionDenied
    sales_membership = accessible_members(project).filter(member=request.user).first()
    admin = bool(sales_membership and sales_membership.role == 20)
    now = timezone.now()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "provision":
            if not admin:
                raise PermissionDenied
            try:
                member_id = forms.UUIDField().clean(request.POST.get("member"))
            except ValidationError:
                return HttpResponseBadRequest("Select a team member.")
            target = get_object_or_404(members, pk=member_id)
            phone = request.POST.get("phone", "").strip()
            if phone and not E164.fullmatch(phone):
                return HttpResponseBadRequest("Use a number with a plus sign and country code.")
            PhoneSeat.objects.update_or_create(membership=target, defaults={"phone": phone, "available_until": None})
        elif action in ("on", "off"):
            hours = request.POST.get("hours", "4")
            if action == "on" and hours not in {"1", "2", "4", "8"}:
                return HttpResponseBadRequest("Choose a shift length.")
            seat, _ = PhoneSeat.objects.get_or_create(membership=membership)
            if action == "on" and not seat.phone:
                return HttpResponseBadRequest("Ask your Sales Desk administrator to set your forwarding number.")
            seat.available_until = now + timedelta(hours=int(hours)) if action == "on" else None
            seat.save(update_fields=["available_until"])
        else:
            return HttpResponseBadRequest("Unknown action.")
        return redirect("votel-desk")
    roster = []
    for member in members.select_related("member", "phone_seat").order_by("member__first_name", "member__email"):
        seat = getattr(member, "phone_seat", None)
        until = (
            seat.available_until
            if seat and seat.phone and seat.available_until and seat.available_until > now
            else None
        )
        roster.append(
            {
                "id": member.pk,
                "label": " ".join(filter(None, (member.member.first_name, member.member.last_name)))
                or member.member.email,
                "until": until,
            }
        )
    own = getattr(membership, "phone_seat", None)
    return render(
        request,
        "sales/phone.html",
        {
            "roster": roster,
            "slug": project.workspace.slug,
            "admin": admin,
            "sales_member": bool(sales_membership),
            "enabled": bool(own and own.phone),
            "my_until": own.available_until if own and own.available_until and own.available_until > now else None,
            "now": now,
        },
    )


def json_object(request):
    if request.content_type != "application/json":
        return JsonResponse({"error": "Expected application/json"}, status=415)
    try:
        body = request.read(32769)
        if len(body) > 32768:
            return JsonResponse({"error": "Payload too large"}, status=413)
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "Expected a JSON object"}, status=400)
    return payload


@never_cache
@csrf_exempt
@require_http_methods(["GET", "POST"])
@transaction.atomic
def availability(request):
    if not has_token(request, "VOTEL_ROUTING_TOKEN"):
        return JsonResponse({"available": False}, status=401)
    params = json_object(request) if request.method == "POST" else request.GET
    if isinstance(params, JsonResponse):
        return params
    call_id = params.get("call_id", "")
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return JsonResponse({"available": False}, status=400)
    project = configured_project(lock=True)
    if not project:
        return JsonResponse({"available": False}, status=503)
    now = timezone.now()
    eligible = (
        PhoneSeat.objects.filter(
            membership__in=phone_members(project),
            available_until__gt=now,
        )
        .exclude(phone="")
        .select_related("membership__member")
    )
    call, _ = PhoneCall.objects.get_or_create(project=project, call_id=call_id)
    if call.activity_id:
        return JsonResponse({"available": False})
    if call.routed_at:
        seat = eligible.filter(pk=call.seat_id).first() if call.seat_id else None
    else:
        seat = eligible.order_by(F("last_offered").asc(nulls_first=True), "pk").first()
        if seat:
            seat.last_offered = now
            seat.save(update_fields=["last_offered"])
        call.seat, call.routed_at = seat, now
        call.save(update_fields=["seat", "routed_at"])
    if seat is None:
        return JsonResponse({"available": False})
    return JsonResponse({"available": True, "rep_email": seat.membership.member.email, "phone": seat.phone})


class CallReport(forms.Form):
    call_id = forms.RegexField(CALL_ID, max_length=512, strip=False)
    outcome = forms.ChoiceField(
        choices=[(s, s) for s in ("qualified", "incomplete", "transferred", "missed", "non_sales")]
    )
    name = forms.CharField(max_length=200, required=False)
    company = forms.CharField(max_length=200, required=False)
    email = forms.EmailField(required=False)
    phone = forms.CharField(max_length=60, required=False)
    service = forms.CharField(max_length=150, required=False)
    need = forms.CharField(max_length=1500, required=False)
    role = forms.CharField(max_length=120, required=False)
    timeline = forms.CharField(max_length=200, required=False)
    budget = forms.CharField(max_length=200, required=False)
    callback_time = forms.CharField(max_length=200, required=False)
    summary = forms.CharField(max_length=3000, required=False)


@never_cache
@csrf_exempt
@require_POST
@transaction.atomic
def receive_call(request):
    if not has_token(request, "VOTEL_INTAKE_TOKEN"):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    payload = json_object(request)
    if isinstance(payload, JsonResponse):
        return payload
    consent = payload.get("follow_up", False)
    # Votel's flat key/value webhook can serialize an interpolated boolean as text.
    if isinstance(consent, str) and consent in ("true", "false"):
        consent = consent == "true"
    if type(consent) is not bool:
        return JsonResponse({"error": "Invalid follow_up flag"}, status=400)
    form = CallReport(payload)
    if any(not isinstance(payload.get(key, ""), str) for key in form.fields) or not form.is_valid():
        return JsonResponse({"error": "Invalid call fields", "fields": list(form.errors)}, status=400)
    data = form.cleaned_data
    project = configured_project(lock=True)
    if not project:
        return JsonResponse({"error": "Sales Desk unavailable"}, status=503)
    call, _ = PhoneCall.objects.get_or_create(project=project, call_id=data["call_id"])
    if call.activity_id:
        return JsonResponse({"saved": True, "activity_id": call.activity_id})
    members = accessible_members(project)
    owner = members.filter(member_id=call.seat.membership.member_id).first() if call.seat_id else None
    if owner is None:
        owner = members.filter(member_id=project.project_lead_id).first() or members.order_by("-role", "pk").first()
    if not owner:
        transaction.set_rollback(True)
        return JsonResponse({"error": "Sales Desk has no active owner"}, status=503)
    owner_email = owner.member.email
    today = timezone.localdate()
    follow_up = consent and bool(data["phone"] or data["email"])
    qualified = (
        data["outcome"] == "qualified"
        and follow_up
        and all(data[k] for k in ("name", "company", "need", "service", "role", "timeline"))
    )
    account, _ = Account.objects.get_or_create(
        project=project,
        name=data["company"] or f"Unidentified inbound call {call.pk}",
        defaults={"source": "Votel inbound"},
    )
    notes = "\n".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in data.items() if v)
    notes += "\nFollow-up requested: " + ("Yes" if consent else "No")
    deal = None
    if qualified:
        contacts = Contact.objects.filter(account=account)
        contact = (
            (
                contacts.filter(email__iexact=data["email"])
                if data["email"]
                else contacts.filter(phone=data["phone"], name__iexact=data["name"])
            )
            .order_by("pk")
            .first()
        )
        if not contact:
            contact = Contact.objects.create(
                account=account, name=data["name"], email=data["email"], phone=data["phone"], job_title=data["role"]
            )
        deal = Deal.objects.create(
            account=account,
            contact=contact,
            name=f"{account.name} · {data['service']}"[:200],
            owner=owner_email,
            service=data["service"],
            value_usd=0,
            next_step="Follow up on inbound inquiry",
            follow_up=today,
        )
    label = (
        "qualified"
        if qualified
        else ("needs review" if data["outcome"] in ("qualified", "incomplete", "missed") else data["outcome"])
    )
    activity = Activity.objects.create(
        account=account,
        deal=deal,
        kind="Call",
        owner=owner_email,
        due=today,
        completed=True,
        subject=f"Inbound call · {label}",
        notes=notes,
    )
    if follow_up or label == "needs review":
        Activity.objects.create(
            account=account,
            deal=deal,
            kind="Task",
            owner=owner_email,
            due=today,
            subject="Follow up with caller" if follow_up else "Review inbound call internally",
            notes=notes,
        )
    call.activity = activity
    call.save(update_fields=["activity"])
    return JsonResponse({"saved": True, "activity_id": activity.pk}, status=201)
