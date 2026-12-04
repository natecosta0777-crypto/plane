# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.core.validators import MinValueValidator
from django.db import models


class Product(models.Model):
    class Status(models.TextChoices):
        UNCLASSIFIED = "unclassified", "Unclassified"
        PLANNED = "planned", "Planned"
        DEVELOPMENT = "development", "In development"
        AVAILABLE = "available", "Available"
        RETIRED = "retired", "Retired"

    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, editable=False)
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    description = models.TextField(blank=True)
    development_module = models.ForeignKey(
        "db.Module",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        help_text="Group features and releases in this Product Development module.",
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [models.UniqueConstraint(fields=["project", "name"], name="sales_product_project_name")]

    def __str__(self):
        return self.name


class Account(models.Model):
    class Relationship(models.TextChoices):
        PROSPECT = "prospect", "Prospect"
        CLIENT = "client", "Client"
        ONBOARDING = "onboarding", "Client · onboarding"
        ACTIVE = "active", "Active client"
        FORMER = "former", "Former client"

    relationship = models.CharField(max_length=16, choices=Relationship.choices, default=Relationship.PROSPECT)
    existing_products = models.ManyToManyField(
        Product,
        blank=True,
        related_name="existing_accounts",
        help_text="Products bought outside the deals recorded here. Won deals are included automatically.",
    )

    # Project membership controls access to the entire account hierarchy.
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, editable=False)
    name = models.CharField(max_length=200)
    website = models.URLField(blank=True)
    source = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [models.UniqueConstraint(fields=["project", "name"], name="sales_account_project_name")]

    def __str__(self):
        return self.name


class Contact(models.Model):
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="contacts")
    name = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=60, blank=True)
    job_title = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return f"{self.name} ({self.account})"


class Deal(models.Model):
    class Stage(models.TextChoices):
        ASSIGNED = "assigned", "Assigned"
        CONTACTED = "contacted", "Contacted"
        BOOKED = "booked", "Discovery booked"
        HELD = "held", "Discovery held"
        PROPOSAL = "proposal", "Proposal sent"
        WON = "won", "Won"
        LOST = "lost", "Lost"

    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="deals")
    contact = models.ForeignKey(Contact, blank=True, null=True, on_delete=models.PROTECT)
    name = models.CharField(max_length=200)
    owner = models.EmailField()
    stage = models.CharField(max_length=12, choices=Stage.choices, default=Stage.ASSIGNED)
    value_usd = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
    products = models.ManyToManyField(Product, blank=True, related_name="deals")
    service = models.CharField(max_length=150, blank=True)
    expected_close = models.DateField(blank=True, null=True)
    next_step = models.CharField(max_length=250, blank=True)
    follow_up = models.DateField(blank=True, null=True)
    outcome_notes = models.TextField(blank=True, help_text="Record the handoff or the reason the deal was lost.")

    def __str__(self):
        return f"{self.name} ({self.account})"


class Activity(models.Model):
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="activities")
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, blank=True, null=True)
    kind = models.CharField(
        max_length=20, choices=[(v, v) for v in ("Call", "Email", "Meeting", "Audit", "Task", "Stage change")]
    )
    subject = models.CharField(max_length=200)
    owner = models.EmailField()
    due = models.DateField()
    completed = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    def __str__(self):
        return self.subject


class PhoneSeat(models.Model):
    membership = models.OneToOneField("db.WorkspaceMember", on_delete=models.CASCADE, related_name="phone_seat")
    phone = models.CharField(max_length=16, blank=True)
    available_until = models.DateTimeField(null=True, blank=True)
    last_offered = models.DateTimeField(null=True, blank=True)


class PhoneCall(models.Model):
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE)
    call_id = models.CharField(max_length=160)
    seat = models.ForeignKey(PhoneSeat, null=True, on_delete=models.SET_NULL)
    activity = models.OneToOneField(Activity, null=True, on_delete=models.PROTECT)
    routed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "call_id"], name="sales_phone_project_call")]
