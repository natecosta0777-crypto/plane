# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django import forms

from .models import Account, Activity, Contact, Deal, Deliverable, Delivery, Order, OrderLine, Product


class ScopedForm(forms.ModelForm):
    def __init__(self, *args, project_id, owners, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("products", "existing_products"):
            if name in self.fields:
                self.fields[name].queryset = Product.objects.filter(project_id=project_id)
        if "account" in self.fields:
            self.fields["account"].queryset = Account.objects.filter(project_id=project_id)
        for name, model in (("contact", Contact), ("deal", Deal), ("order", Order), ("delivery", Delivery)):
            if name in self.fields:
                self.fields[name].queryset = model.objects.filter(account__project_id=project_id).select_related(
                    "account"
                )
        if "owner" in self.fields:
            emails = set(owners)
            if self.instance.pk:
                emails.add(self.instance.owner)
            self.fields["owner"] = forms.ChoiceField(choices=[(email, email) for email in sorted(emails)])
        for field in self.fields.values():
            if isinstance(field, forms.DateField):
                field.widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")

    def clean(self):
        data = super().clean()
        account = data.get("account")
        for name in ("contact", "deal", "order"):
            linked = data.get(name)
            if linked and account and linked.account_id != account.pk:
                self.add_error(name, "Choose a record belonging to the selected account.")
        return data


class ProductForm(ScopedForm):
    def __init__(self, *args, modules, **kwargs):
        super().__init__(*args, **kwargs)
        if modules is None:
            del self.fields["development_module"]
        else:
            self.fields["development_module"].queryset = modules

    class Meta:
        model = Product
        fields = ["name", "sku", "status", "price_usd", "billing", "checkout_url", "description", "development_module"]


class AccountForm(ScopedForm):
    def __init__(self, data=None, *args, **kwargs):
        # Older account forms did not send a relationship field.
        if data is not None and "relationship" not in data:
            data = data.copy()
            data["relationship"] = kwargs["instance"].relationship
        super().__init__(data, *args, **kwargs)

    def clean(self):
        data = super().clean()
        if data.get("relationship") == Account.Relationship.PROSPECT:
            if data.get("existing_products") or (self.instance.pk and self.instance.deals.filter(stage="won").exists()):
                self.add_error("relationship", "Choose a client status for an account with purchases.")
        return data

    class Meta:
        model = Account
        fields = ["name", "relationship", "website", "source", "existing_products", "notes", "is_test"]


class ContactForm(ScopedForm):
    class Meta:
        model = Contact
        fields = ["account", "name", "email", "phone", "job_title"]


class DealForm(ScopedForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.service:
            del self.fields["service"]
        else:
            self.fields["service"].label = "Original service description"

    class Meta:
        model = Deal
        fields = [
            "name",
            "account",
            "contact",
            "owner",
            "products",
            "service",
            "stage",
            "value_usd",
            "expected_close",
            "next_step",
            "follow_up",
            "outcome_notes",
        ]

    def clean(self):
        data = super().clean()
        if data.get("stage") in (Deal.Stage.WON, Deal.Stage.LOST):
            if not data.get("outcome_notes"):
                self.add_error("outcome_notes", "Record the outcome before closing this deal.")
        else:
            for field in ("next_step", "follow_up"):
                if not data.get(field):
                    self.add_error(field, "Give this open deal a next action and date.")
        return data


class ActivityForm(ScopedForm):
    class Meta:
        model = Activity
        fields = ["account", "deal", "kind", "subject", "owner", "due", "completed", "notes"]


class OrderForm(ScopedForm):
    class Meta:
        model = Order
        fields = [
            "name",
            "account",
            "deal",
            "kind",
            "status",
            "amount",
            "currency",
            "ordered_on",
            "paid_on",
            "reference",
            "notes",
        ]

    def clean(self):
        data = super().clean()
        if data.get("status") == Order.Status.PAID and not data.get("paid_on"):
            self.add_error("paid_on", "Record the date a paid order was settled.")
        return data


class OrderLineForm(forms.ModelForm):
    def __init__(self, *args, project_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if project_id is not None:
            self.fields["product"].queryset = Product.objects.filter(project_id=project_id)

    class Meta:
        model = OrderLine
        fields = ["product", "quantity", "unit_price"]


OrderLineFormSet = forms.inlineformset_factory(Order, OrderLine, form=OrderLineForm, extra=3, can_delete=True)


class DeliveryForm(ScopedForm):
    class Meta:
        model = Delivery
        fields = [
            "name",
            "account",
            "order",
            "owner",
            "stage",
            "blocked_on",
            "promised_on",
            "live_on",
            "revisions",
            "notes",
        ]

    def clean(self):
        data = super().clean()
        if data.get("stage") == Delivery.Stage.LIVE and not data.get("live_on"):
            self.add_error("live_on", "Record the date this went live.")
        return data


class DeliverableForm(ScopedForm):
    class Meta:
        model = Deliverable
        fields = ["delivery", "name", "status", "url", "approved_by", "approved_on"]

    def clean(self):
        data = super().clean()
        if data.get("status") == Deliverable.Status.DELIVERED and not data.get("approved_by"):
            self.add_error("approved_by", "Record who signed this off before marking it delivered.")
        return data
