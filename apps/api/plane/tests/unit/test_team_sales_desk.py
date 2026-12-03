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
