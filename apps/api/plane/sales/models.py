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

    class Billing(models.TextChoices):
        ONE_TIME = "one_time", "One-time"
        MONTHLY = "monthly", "Monthly"

    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, editable=False)
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    description = models.TextField(blank=True)
    sku = models.CharField(max_length=40, blank=True, help_text="Short code shared with checkout and reporting.")
    price_usd = models.DecimalField(
        max_digits=14, decimal_places=2, blank=True, null=True, validators=[MinValueValidator(0)]
    )
    billing = models.CharField(max_length=8, choices=Billing.choices, default=Billing.ONE_TIME)
    checkout_url = models.URLField(blank=True, help_text="The live checkout or order form that sells this product.")
    development_module = models.ForeignKey(
        "db.Module",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        help_text="Group features and releases in this Product Development module.",
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["project", "name"], name="sales_product_project_name"),
            models.UniqueConstraint(
                fields=["project", "sku"], condition=~models.Q(sku=""), name="sales_product_project_sku"
            ),
        ]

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
    is_test = models.BooleanField(
        default=False, help_text="Seeded or QA record. Excluded from every pipeline count and report."
    )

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
    sub_stage = models.CharField(
        max_length=60, blank=True, help_text="The upstream tag behind this stage, kept verbatim."
    )
    external_id = models.CharField(
        max_length=120, blank=True, help_text="Identifier from the system that created this deal."
    )
    stage_changed_on = models.DateField(blank=True, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["external_id"], condition=~models.Q(external_id=""), name="sales_deal_external_id"
            )
        ]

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
    created_on = models.DateField(auto_now_add=True, null=True)
    external_event_id = models.CharField(
        max_length=120, blank=True, help_text="Identifier of the upstream event that created this record."
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["external_event_id"],
                condition=~models.Q(external_event_id=""),
                name="sales_activity_external_event",
            )
        ]

    def __str__(self):
        return self.subject


class PhoneSeat(models.Model):
    membership = models.OneToOneField("db.WorkspaceMember", on_delete=models.CASCADE, related_name="phone_seat")
    phone = models.CharField(max_length=16, blank=True)
    available_until = models.DateTimeField(null=True, blank=True)
    last_offered = models.DateTimeField(null=True, blank=True)


class PhoneCall(models.Model):
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE)
    call_id = models.CharField(max_length=512)
    seat = models.ForeignKey(PhoneSeat, null=True, on_delete=models.SET_NULL)
    activity = models.OneToOneField(Activity, null=True, on_delete=models.PROTECT)
    routed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "call_id"], name="sales_phone_project_call")]


class Order(models.Model):
    """What an account actually bought. A deal can produce several of these over its life."""

    class Kind(models.TextChoices):
        NEW = "new", "New business"
        UPSELL = "upsell", "Upsell"
        RENEWAL = "renewal", "Renewal"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        PAID = "paid", "Paid"
        FAILED = "failed", "Payment failed"
        REFUNDED = "refunded", "Refunded"

    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="orders")
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, blank=True, null=True, related_name="orders")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=7, choices=Kind.choices, default=Kind.NEW)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.DRAFT)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, default="usd", help_text="ISO code of the amount, lowercase.")
    ordered_on = models.DateField()
    paid_on = models.DateField(blank=True, null=True)
    reference = models.CharField(
        max_length=120, blank=True, help_text="Payment or invoice reference from the provider."
    )
    subscription_ref = models.CharField(
        max_length=120, blank=True, help_text="Recurring plan this order belongs to. Repeat charges are renewals."
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-ordered_on", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["reference"], condition=~models.Q(reference=""), name="sales_order_reference"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.account})"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_lines")
    quantity = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.quantity} x {self.product}"


class Delivery(models.Model):
    """One build or engagement owed to a client, from payment through to live and ongoing work."""

    class Stage(models.TextChoices):
        INTAKE_SENT = "intake_sent", "Intake sent"
        INTAKE_HELD = "intake_held", "Intake received"
        READY = "ready", "Access and brief ready"
        DESIGN = "design", "Design"
        INTERNAL = "internal", "Internal review"
        CLIENT = "client", "Client review"
        REVISIONS = "revisions", "Revisions"
        BUILD = "build", "Build and QA"
        VERIFY = "verify", "Release and verify"
        LIVE = "live", "Live"
        ONGOING = "ongoing", "Ongoing fulfilment"

    class Blocker(models.TextChoices):
        CLIENT = "client", "Waiting on the client"
        US = "us", "Waiting on us"
        VENDOR = "vendor", "Waiting on a vendor"

    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="deliveries")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, blank=True, null=True, related_name="deliveries")
    name = models.CharField(max_length=200)
    owner = models.EmailField()
    stage = models.CharField(max_length=11, choices=Stage.choices, default=Stage.INTAKE_SENT)
    blocked_on = models.CharField(max_length=6, choices=Blocker.choices, blank=True)
    promised_on = models.DateField(blank=True, null=True)
    live_on = models.DateField(blank=True, null=True)
    upsell_due = models.DateField(
        blank=True, null=True, help_text="Set automatically 30 days after the delivery goes live."
    )
    revisions = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["promised_on", "pk"]

    def __str__(self):
        return f"{self.name} ({self.account})"


class Deliverable(models.Model):
    class Status(models.TextChoices):
        NOT_STARTED = "not_started", "Not started"
        IN_PROGRESS = "in_progress", "In progress"
        INTERNAL = "internal", "Internal review"
        CLIENT = "client", "With the client"
        DELIVERED = "delivered", "Delivered"

    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="deliverables")
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=11, choices=Status.choices, default=Status.NOT_STARTED)
    url = models.URLField(blank=True)
    approved_by = models.EmailField(blank=True)
    approved_on = models.DateField(blank=True, null=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.name
