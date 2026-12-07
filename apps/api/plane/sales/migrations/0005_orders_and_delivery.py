# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0004_sip_call_identifiers"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="sku",
            field=models.CharField(
                blank=True, help_text="Short code shared with checkout and reporting.", max_length=40
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="price_usd",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="billing",
            field=models.CharField(
                choices=[("one_time", "One-time"), ("monthly", "Monthly")], default="one_time", max_length=8
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="checkout_url",
            field=models.URLField(blank=True, help_text="The live checkout or order form that sells this product."),
        ),
        migrations.AddConstraint(
            model_name="product",
            constraint=models.UniqueConstraint(
                condition=models.Q(("sku", ""), _negated=True),
                fields=("project", "sku"),
                name="sales_product_project_sku",
            ),
        ),
        migrations.AddField(
            model_name="account",
            name="is_test",
            field=models.BooleanField(
                default=False,
                help_text="Seeded or QA record. Excluded from every pipeline count and report.",
            ),
        ),
        migrations.AddField(
            model_name="deal",
            name="sub_stage",
            field=models.CharField(
                blank=True, help_text="The upstream tag behind this stage, kept verbatim.", max_length=60
            ),
        ),
        migrations.AddField(
            model_name="deal",
            name="external_id",
            field=models.CharField(
                blank=True, help_text="Identifier from the system that created this deal.", max_length=120
            ),
        ),
        migrations.AddField(
            model_name="deal",
            name="stage_changed_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="deal",
            constraint=models.UniqueConstraint(
                condition=models.Q(("external_id", ""), _negated=True),
                fields=("external_id",),
                name="sales_deal_external_id",
            ),
        ),
        migrations.AddField(
            model_name="activity",
            name="created_on",
            field=models.DateField(auto_now_add=True, null=True),
        ),
        migrations.AddField(
            model_name="activity",
            name="external_event_id",
            field=models.CharField(
                blank=True,
                help_text="Identifier of the upstream event that created this record.",
                max_length=120,
            ),
        ),
        migrations.AddConstraint(
            model_name="activity",
            constraint=models.UniqueConstraint(
                condition=models.Q(("external_event_id", ""), _negated=True),
                fields=("external_event_id",),
                name="sales_activity_external_event",
            ),
        ),
        migrations.CreateModel(
            name="Order",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200)),
                (
                    "kind",
                    models.CharField(
                        choices=[("new", "New business"), ("upsell", "Upsell"), ("renewal", "Renewal")],
                        default="new",
                        max_length=7,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "Draft"),
                            ("sent", "Sent"),
                            ("paid", "Paid"),
                            ("failed", "Payment failed"),
                            ("refunded", "Refunded"),
                        ],
                        default="draft",
                        max_length=8,
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2, max_digits=14, validators=[django.core.validators.MinValueValidator(0)]
                    ),
                ),
                (
                    "currency",
                    models.CharField(default="usd", help_text="ISO code of the amount, lowercase.", max_length=3),
                ),
                ("ordered_on", models.DateField()),
                ("paid_on", models.DateField(blank=True, null=True)),
                (
                    "reference",
                    models.CharField(
                        blank=True, help_text="Payment or invoice reference from the provider.", max_length=120
                    ),
                ),
                (
                    "subscription_ref",
                    models.CharField(
                        blank=True,
                        help_text="Recurring plan this order belongs to. Repeat charges are renewals.",
                        max_length=120,
                    ),
                ),
                ("notes", models.TextField(blank=True)),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="orders", to="sales.account"
                    ),
                ),
                (
                    "deal",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="orders",
                        to="sales.deal",
                    ),
                ),
            ],
            options={"ordering": ["-ordered_on", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.UniqueConstraint(
                condition=models.Q(("reference", ""), _negated=True),
                fields=("reference",),
                name="sales_order_reference",
            ),
        ),
        migrations.CreateModel(
            name="OrderLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "quantity",
                    models.PositiveIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1)]),
                ),
                (
                    "unit_price",
                    models.DecimalField(
                        decimal_places=2, max_digits=14, validators=[django.core.validators.MinValueValidator(0)]
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="sales.order"
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="order_lines", to="sales.product"
                    ),
                ),
            ],
            options={"ordering": ["pk"]},
        ),
        migrations.CreateModel(
            name="Delivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200)),
                ("owner", models.EmailField(max_length=254)),
                (
                    "stage",
                    models.CharField(
                        choices=[
                            ("intake_sent", "Intake sent"),
                            ("intake_held", "Intake received"),
                            ("ready", "Access and brief ready"),
                            ("design", "Design"),
                            ("internal", "Internal review"),
                            ("client", "Client review"),
                            ("revisions", "Revisions"),
                            ("build", "Build and QA"),
                            ("verify", "Release and verify"),
                            ("live", "Live"),
                            ("ongoing", "Ongoing fulfilment"),
                        ],
                        default="intake_sent",
                        max_length=11,
                    ),
                ),
                (
                    "blocked_on",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("client", "Waiting on the client"),
                            ("us", "Waiting on us"),
                            ("vendor", "Waiting on a vendor"),
                        ],
                        max_length=6,
                    ),
                ),
                ("promised_on", models.DateField(blank=True, null=True)),
                ("live_on", models.DateField(blank=True, null=True)),
                (
                    "upsell_due",
                    models.DateField(
                        blank=True,
                        help_text="Set automatically 30 days after the delivery goes live.",
                        null=True,
                    ),
                ),
                ("revisions", models.PositiveIntegerField(default=0)),
                ("notes", models.TextField(blank=True)),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="deliveries", to="sales.account"
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="deliveries",
                        to="sales.order",
                    ),
                ),
            ],
            options={"ordering": ["promised_on", "pk"]},
        ),
        migrations.CreateModel(
            name="Deliverable",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("not_started", "Not started"),
                            ("in_progress", "In progress"),
                            ("internal", "Internal review"),
                            ("client", "With the client"),
                            ("delivered", "Delivered"),
                        ],
                        default="not_started",
                        max_length=11,
                    ),
                ),
                ("url", models.URLField(blank=True)),
                ("approved_by", models.EmailField(blank=True, max_length=254)),
                ("approved_on", models.DateField(blank=True, null=True)),
                (
                    "delivery",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="deliverables",
                        to="sales.delivery",
                    ),
                ),
            ],
            options={"ordering": ["pk"]},
        ),
    ]
