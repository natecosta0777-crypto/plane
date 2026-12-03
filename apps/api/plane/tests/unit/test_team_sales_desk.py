# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from plane.db.models import IssueView, Project, ProjectMember, State, WorkspaceMember
from plane.sales.models import Account, Activity, Contact, Deal


pytestmark = [pytest.mark.unit, pytest.mark.django_db]


@pytest.fixture
def desk(workspace, create_user, client):
    call_command("setup_team_desk", workspace=workspace.slug, owner=create_user.email)
    client.force_login(create_user)
    return Project.objects.get(workspace=workspace, external_id="sales")


def test_setup_is_repeatable(desk, workspace, create_user):
    call_command("setup_team_desk", workspace=workspace.slug, owner=create_user.email)
    assert Project.objects.filter(workspace=workspace, network=0).count() == 2
    board = IssueView.objects.get(project__external_id="product")
    assert board.display_filters["layout"] == "kanban"
    assert list(State.objects.filter(project=board.project).values_list("name", flat=True)) == [
        "Backlog",
        "Discovery",
        "In Development",
        "Testing",
        "Released",
        "Cancelled",
    ]
    with pytest.raises(CommandError):
        call_command("setup_team_desk", workspace=workspace.slug, owner="absent@example.org")


def test_sales_cycle(desk, workspace, create_user, client):
    def url(route, *parts):
        return reverse(route, args=[workspace.slug, *parts])

    assert client.post(url("sales-new", "accounts"), {"name": "Test account"}).status_code == 302
    account = Account.objects.get(name="Test account")
    assert client.post(url("sales-new", "contacts"), {"account": account.pk, "name": "Buyer"}).status_code == 302
    contact = Contact.objects.get(account=account)
    fields = dict(
        name="Audit package",
        account=account.pk,
        contact=contact.pk,
        owner=create_user.email,
        stage="proposal",
        value_usd="200.50",
        next_step="Review proposal",
        follow_up="2025-01-02",
    )
    assert client.post(url("sales-new", "deals"), fields).status_code == 302
    deal = Deal.objects.get(account=account)
    page = client.get(url("sales-home"))
    assert page.status_code == 200
    assert page.context["pipeline"] == deal.value_usd
    assert list(page.context["followups"]) == [deal]
    fields.update(stage="won", outcome_notes="Signed. Schedule kickoff.")
    for _ in range(2):
        assert client.post(url("sales-edit", "deals", deal.pk), fields).status_code == 302
    assert Activity.objects.filter(deal=deal, kind="Task").count() == 1
    page = client.get(url("sales-home"))
    assert page.context["won"] == deal.value_usd and page.context["pipeline"] == 0
    assert b"Audit package" in client.get(url("sales-edit", "accounts", account.pk)).content


def test_private_scope_and_link_validation(desk, workspace, create_user, client):
    account = Account.objects.create(project=desk, name="One")
    other = Account.objects.create(project=desk, name="Two")
    other_contact = Contact.objects.create(account=other, name="Other buyer")
    fields = dict(
        name="Wrong account",
        account=account.pk,
        contact=other_contact.pk,
        owner=create_user.email,
        stage="assigned",
        value_usd="50",
        next_step="Call",
        follow_up="2025-01-02",
    )
    response = client.post(reverse("sales-new", args=[workspace.slug, "deals"]), fields)
    assert "contact" in response.context["form"].errors
    foreign = Account.objects.create(project=Project.objects.get(external_id="product"), name="Other project")
    assert client.get(reverse("sales-edit", args=[workspace.slug, "accounts", foreign.pk])).status_code == 404
    home = reverse("sales-home", args=[workspace.slug])
    ProjectMember.objects.filter(project=desk, member=create_user).update(role=5)
    assert client.get(home).status_code == 403
    ProjectMember.objects.filter(project=desk, member=create_user).update(role=20)
    WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(is_active=False)
    assert client.get(home).status_code == 403


def test_client_and_product_lifecycle(desk, workspace, create_user, client):
    from plane.db.models import Module
    from plane.sales.models import Product

    def path(route, *parts):
        return reverse(route, args=[workspace.slug, *parts])

    development = Project.objects.get(workspace=workspace, external_id="product")
    module = Module.objects.create(project=development, workspace=workspace, name="Release scope")
    product_fields = {"name": "Audit product", "status": "development", "development_module": module.pk}
    assert client.post(path("sales-new", "products"), product_fields).status_code == 302
    product = Product.objects.get(project=desk)
    account = Account.objects.create(project=desk, name="Prospect account")
    fields = {
        "name": "First order",
        "account": account.pk,
        "owner": create_user.email,
        "value_usd": "90",
        "products": [product.pk],
        "stage": "won",
        "outcome_notes": "Deliver.",
    }
    assert client.post(path("sales-new", "deals"), fields).status_code == 302
    account.refresh_from_db()
    assert account.relationship == "onboarding"
    assert account in client.get(path("sales-list", "clients")).context["records"]
    page = client.get(path("sales-edit", "clients", account.pk))
    assert product in dict(page.context["related"])["products"]
    page = client.get(path("sales-edit", "products", product.pk))
    assert account in dict(page.context["related"])["accounts"]
    assert page.context["module"] == module
    assert (
        client.post(
            path("sales-new", "clients"),
            {"name": "Existing client", "relationship": "active", "existing_products": [product.pk]},
        ).status_code
        == 302
    )
    assert b"Existing client" in client.get(path("sales-edit", "products", product.pk)).content
    foreign = Product.objects.create(name="Outside catalog", project=development)
    fields["products"] = [foreign.pk]
    assert "products" in client.post(path("sales-new", "deals"), fields).context["form"].errors
    ProjectMember.objects.filter(project=development, member=create_user).update(is_active=False)
    page = client.get(path("sales-edit", "products", product.pk))
    assert b"Release scope" not in page.content
    assert "development_module" not in page.context["form"].fields
    product_fields["development_module"] = ""
    assert client.post(path("sales-edit", "products", product.pk), product_fields).status_code == 302
    product.refresh_from_db()
    assert product.development_module_id == module.pk


def test_backfill_old_sales(desk):
    from importlib import import_module
    from django.apps import apps
    from django.db import connection
    from plane.sales.models import Product

    account = Account.objects.create(project=desk, name="Historical")
    deal = Deal.objects.create(
        account=account,
        name="Prior purchase",
        stage="won",
        service=" Existing offer ",
        value_usd=100,
        owner="owner@example.org",
    )
    migrate = import_module("plane.sales.migrations.0002_clients_and_products").connect_existing_sales
    with connection.schema_editor(atomic=False) as editor:
        migrate(apps, editor)
    account.refresh_from_db()
    assert account.relationship == "client"
    assert list(deal.products.all()) == [
        Product.objects.get(project=desk, name="Existing offer", status="unclassified")
    ]
