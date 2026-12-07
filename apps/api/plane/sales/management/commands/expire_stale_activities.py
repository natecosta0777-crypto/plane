# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from plane.sales.models import Activity

STALE_AFTER = 30


class Command(BaseCommand):
    help = "Close activities nobody has touched since well past their due date."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=STALE_AFTER,
            help=f"How many days past due an open activity may sit before it is closed. Default {STALE_AFTER}.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be closed without changing anything.",
        )

    def handle(self, *args, **options):
        cutoff = timezone.localdate() - timedelta(days=options["days"])
        stale = Activity.objects.filter(completed=False, due__lt=cutoff)
        count = stale.count()
        if options["dry_run"]:
            self.stdout.write(f"{count} activities are more than {options['days']} days past due.")
            return
        for activity in stale.iterator(chunk_size=500):
            note = f"Closed automatically: more than {options['days']} days past due with no movement."
            activity.notes = f"{activity.notes}\n{note}".strip()
            activity.completed = True
            activity.save(update_fields=["notes", "completed"])
        self.stdout.write(f"Closed {count} stale activities.")
