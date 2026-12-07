# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from plane.db.models import Project
from plane.sales.models import Account, Activity, Deal, Delivery, Order, OrderLine, Product

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


@pytest.fixture
def desk(workspace, create_user, client):
    call_command("setup_team_desk", workspace=workspace.slug, owner=create_user.email)
    project = Project.objects.get(workspace=workspace, external_id="sales")
    client.force_login(create_user)
    return project, create_user


def post_deal(client, slug, deal, **changes):
    payload = {
        "name": deal.name,
        "contact": "",
        "owner": deal.owner,
        "stage": deal.stage,
        "value_usd": deal.value_usd,
        "products": [str(p.pk) for p in deal.products.all()],
        "expected_close": "",
        "next_step": deal.next_step,
        "follow_up": deal.follow_up or "",
        "outcome_notes": deal.outcome_notes,
    }
    payload.update(changes)
    return client.post(reverse("sales-edit", args=[slug, "deals", deal.pk]), payload)


def test_winning_a_deal_creates_the_order_the_lines_and_the_delivery(desk, client):
    project, user = desk
    slug = project.workspace.slug
    product = Product.objects.create(project=project, name="Website build, 5 pages", price_usd=1500)
    account = Account.objects.create(project=project, name="Brisa Pools")
    deal = Deal.objects.create(
        account=account, name="Website for Brisa", owner=user.email, value_usd=1500, next_step="Send proposal"
    )
    deal.products.add(product)

    response = post_deal(client, slug, deal, stage=Deal.Stage.WON, outcome_notes="Signed, deposit taken.")
    assert response.status_code == 302

    order = Order.objects.get(deal=deal)
    assert order.kind == Order.Kind.NEW
    assert order.amount == 1500 and order.currency == "usd"
    line = OrderLine.objects.get(order=order)
    assert line.product == product and line.unit_price == 1500

    delivery = Delivery.objects.get(order=order)
    assert delivery.stage == Delivery.Stage.INTAKE_SENT
    assert delivery.owner == user.email
    account.refresh_from_db()
    assert account.relationship == Account.Relationship.ONBOARDING
    deal.refresh_from_db()
    assert deal.stage_changed_on == timezone.localdate()


def test_a_second_win_on_the_same_account_is_an_upsell(desk, client):
    project, user = desk
    slug = project.workspace.slug
    account = Account.objects.create(project=project, name="Harmony Ridge")
    for index in (1, 2):
        deal = Deal.objects.create(
            account=account, name=f"Deal {index}", owner=user.email, value_usd=500, next_step="Call"
        )
        post_deal(client, slug, deal, stage=Deal.Stage.WON, outcome_notes="Closed.")
    kinds = sorted(Order.objects.filter(account=account).values_list("kind", flat=True))
    assert kinds == [Order.Kind.NEW, Order.Kind.UPSELL]


def test_going_live_sets_the_upsell_date_and_activates_the_client(desk, client):
    project, user = desk
    slug = project.workspace.slug
    account = Account.objects.create(
        project=project, name="Footprints Beachside", relationship=Account.Relationship.ONBOARDING
    )
    delivery = Delivery.objects.create(account=account, name="Footprints site", owner=user.email)
    live_on = timezone.localdate()

    response = client.post(
        reverse("sales-edit", args=[slug, "deliveries", delivery.pk]),
        {
            "name": delivery.name,
            "order": "",
            "owner": user.email,
            "stage": Delivery.Stage.LIVE,
            "blocked_on": "",
            "promised_on": "",
            "live_on": live_on.isoformat(),
            "revisions": 0,
            "notes": "",
        },
    )
    assert response.status_code == 302

    delivery.refresh_from_db()
    assert delivery.upsell_due == live_on + timedelta(days=30)
    account.refresh_from_db()
    assert account.relationship == Account.Relationship.ACTIVE
    assert Activity.objects.filter(account=account, due=delivery.upsell_due).exists()


def test_test_accounts_stay_out_of_the_pipeline_numbers(desk, client):
    project, user = desk
    slug = project.workspace.slug
    real = Account.objects.create(project=project, name="Real trades co")
    seeded = Account.objects.create(project=project, name="ZZ Test co", is_test=True)
    for account, value in ((real, 1000), (seeded, 9999)):
        Deal.objects.create(
            account=account, name=f"{account.name} deal", owner=user.email, value_usd=value, next_step="Call"
        )

    response = client.get(reverse("sales-home", args=[slug]))
    assert response.context["pipeline"] == 1000


def test_stale_activities_close_themselves(desk):
    project, user = desk
    account = Account.objects.create(project=project, name="Quiet co")
    old = Activity.objects.create(
        account=account,
        kind="Task",
        subject="Chase the intake",
        owner=user.email,
        due=timezone.localdate() - timedelta(days=60),
    )
    recent = Activity.objects.create(
        account=account,
        kind="Task",
        subject="Call back",
        owner=user.email,
        due=timezone.localdate() - timedelta(days=2),
    )

    call_command("expire_stale_activities")

    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.completed is True and "Closed automatically" in old.notes
    assert recent.completed is False
