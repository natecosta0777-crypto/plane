# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import os

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from plane.db.models import IssueView, Module, Project, ProjectMember, WorkspaceMember

from .forms import AccountForm, ActivityForm, ContactForm, DealForm, ProductForm
from .models import Account, Activity, Contact, Deal, Product

SOURCE = "team-sales-and-product"
FORMS = {
    "clients": AccountForm,
    "products": ProductForm,
    "accounts": AccountForm,
    "contacts": ContactForm,
    "deals": DealForm,
    "activities": ActivityForm,
}


def accessible_members(project):
    active_users = WorkspaceMember.objects.filter(
        workspace_id=project.workspace_id, is_active=True, role__gte=15
    ).values("member_id")
    return ProjectMember.objects.filter(
        project=project, member_id__in=active_users, is_active=True, member__is_active=True, role__gte=15
    )


@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def desk(request, slug, section="overview", pk=None, edit=False):
    project = get_object_or_404(
        Project, workspace__slug=slug, external_source=SOURCE, external_id="sales", network=0, archived_at__isnull=True
    )
    members = accessible_members(project)
    if not request.user.is_authenticated or not members.filter(member=request.user).exists():
        raise PermissionDenied
    accounts = Account.objects.filter(project_id=project.pk)
    deals = Deal.objects.filter(account__in=accounts).select_related("account", "contact")
    activities = Activity.objects.filter(account__in=accounts).select_related("account", "deal")
    clients = accounts.exclude(relationship=Account.Relationship.PROSPECT)
    products = Product.objects.filter(project=project)
    development = Project.objects.filter(
        workspace=project.workspace, network=0, external_source=SOURCE, external_id="product", archived_at__isnull=True
    ).first()
    can_see_development = (
        development is not None and accessible_members(development).filter(member=request.user).exists()
    )
    today = timezone.localdate()
    context = {"slug": slug, "section": section, "sections": list(FORMS), "phone_desk_enabled": slug == os.environ.get("VOTEL_WORKSPACE_SLUG")}
    if can_see_development:
        context["board"] = IssueView.objects.filter(
            project=development, name="Product board", access=1, archived_at__isnull=True
        ).first()
    if section == "overview":
        open_deals = deals.exclude(stage__in=[Deal.Stage.WON, Deal.Stage.LOST])
        context.update(
            current_clients=clients.exclude(relationship=Account.Relationship.FORMER).count(),
            product_count=products.count(),
            pipeline=open_deals.aggregate(value=Sum("value_usd"))["value"] or 0,
            won=deals.filter(stage=Deal.Stage.WON).aggregate(value=Sum("value_usd"))["value"] or 0,
            stages=[(name, deals.filter(stage=key).order_by("follow_up", "pk")) for key, name in Deal.Stage.choices],
            followups=open_deals.filter(follow_up__lte=today).order_by("follow_up"),
            tasks=activities.filter(completed=False, due__lte=today).order_by("due"),
        )
    else:
        if section not in FORMS:
            raise Http404
        form_class = FORMS[section]
        context["record_type"] = "client" if section == "clients" else form_class.Meta.model._meta.verbose_name
        records = {
            "clients": clients,
            "products": products,
            "accounts": accounts,
            "contacts": Contact.objects.filter(account__in=accounts).select_related("account"),
            "deals": deals.prefetch_related("products"),
            "activities": activities,
        }[section]
        if edit:
            if pk and request.method == "POST":
                records = records.select_for_update(of=("self",))
            instance = get_object_or_404(records, pk=pk) if pk else form_class.Meta.model()
            prior_stage = instance.stage if section == "deals" and pk else None
            if section in ("clients", "products", "accounts"):
                instance.project_id = project.pk
            extra = {}
            if section == "products":
                extra["modules"] = Module.objects.filter(project=development) if can_see_development else None
            if section == "clients":
                context["record_type"] = "client"
                if not pk:
                    instance.relationship = Account.Relationship.ONBOARDING
            form = form_class(
                request.POST if request.method == "POST" else None,
                instance=instance,
                project_id=project.pk,
                owners=members.values_list("member__email", flat=True),
                initial={"owner": request.user.email} if not pk else None,
                **extra,
            )
            if section == "clients":
                form.fields["relationship"].choices = [
                    (key, label) for key, label in Account.Relationship.choices if key != Account.Relationship.PROSPECT
                ]
            # Moving a contact or deal would invalidate existing dependent links.
            if pk and "account" in form.fields:
                form.fields["account"].disabled = True
            if request.method == "POST" and form.is_valid():
                try:
                    with transaction.atomic():
                        saved = form.save()
                        if section == "deals" and saved.stage != prior_stage:
                            Activity.objects.create(
                                account=saved.account,
                                deal=saved,
                                owner=request.user.email,
                                kind="Stage change",
                                subject=f"Deal moved to {saved.get_stage_display()}",
                                due=today,
                                completed=True,
                                notes=saved.outcome_notes if saved.stage in (Deal.Stage.WON, Deal.Stage.LOST) else "",
                            )
                            if saved.stage == Deal.Stage.WON:
                                accounts.filter(
                                    pk=saved.account_id,
                                    relationship__in=[Account.Relationship.PROSPECT, Account.Relationship.FORMER],
                                ).update(relationship=Account.Relationship.ONBOARDING)
                                Activity.objects.create(
                                    account=saved.account,
                                    deal=saved,
                                    owner=saved.owner,
                                    kind="Task",
                                    subject="Hand off the closed deal to delivery",
                                    due=today,
                                    notes=saved.outcome_notes,
                                )
                except IntegrityError:
                    if (
                        section not in ("accounts", "clients", "products")
                        or not form_class.Meta.model.objects.filter(project=project)
                        .filter(name=form.cleaned_data["name"])
                        .exclude(pk=pk)
                        .exists()
                    ):
                        raise
                    form.add_error("name", "This name is already in use.")
                else:
                    return redirect("sales-list", slug=slug, section=section)
            context["form"] = form
            if pk and section == "products":
                context["related"] = [
                    ("deals", deals.filter(products=instance)),
                    (
                        "accounts",
                        accounts.filter(
                            Q(existing_products=instance) | Q(deals__products=instance, deals__stage=Deal.Stage.WON)
                        ).distinct(),
                    ),
                ]
                if can_see_development and instance.development_module_id:
                    context["module"] = Module.objects.filter(
                        pk=instance.development_module_id, project=development
                    ).first()
            if pk and section in ("clients", "accounts"):
                context["related"] = [
                    (
                        "products",
                        products.filter(
                            Q(existing_accounts=instance) | Q(deals__account=instance, deals__stage=Deal.Stage.WON)
                        ).distinct(),
                    ),
                    ("contacts", instance.contacts.all()),
                    ("deals", instance.deals.all()),
                    ("activities", instance.activities.order_by("-due", "-pk")),
                ]
        else:
            query = request.GET.get("q", "").strip()
            field = "subject" if section == "activities" else "name"
            if query:
                records = records.filter(**{f"{field}__icontains": query})
            context.update(records=records.order_by(field, "pk"), query=query)
    return render(request, "sales/desk.html", context)
