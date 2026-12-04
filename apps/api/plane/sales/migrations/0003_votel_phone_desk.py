# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0125_reset_project_deploy_board_identity"),
        ("sales", "0002_clients_and_products"),
    ]

    operations = [
        migrations.CreateModel(
            name="PhoneSeat",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phone", models.CharField(blank=True, max_length=16)),
                ("available_until", models.DateTimeField(blank=True, null=True)),
                ("last_offered", models.DateTimeField(blank=True, null=True)),
                (
                    "membership",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, related_name="phone_seat", to="db.workspacemember"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="PhoneCall",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("call_id", models.CharField(max_length=160)),
                ("routed_at", models.DateTimeField(null=True)),
                (
                    "activity",
                    models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, to="sales.activity"),
                ),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="db.project")),
                (
                    "seat",
                    models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to="sales.phoneseat"),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("project", "call_id"), name="sales_phone_project_call")
                ],
            },
        ),
    ]
