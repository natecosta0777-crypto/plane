# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0003_votel_phone_desk"),
    ]

    operations = [
        migrations.AlterField(
            model_name="phonecall",
            name="call_id",
            field=models.CharField(max_length=512),
        ),
    ]
