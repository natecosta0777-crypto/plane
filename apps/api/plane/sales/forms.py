# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django import forms

from .models import Account, Activity, Contact, Deal


class ScopedForm(forms.ModelForm):
    def __init__(self, *args, project_id, owners, **kwargs):
        super().__init__(*args, **kwargs)
        if "account" in self.fields:
            self.fields["account"].queryset = Account.objects.filter(project_id=project_id)
        for name, model in (("contact", Contact), ("deal", Deal)):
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
        for name in ("contact", "deal"):
            linked = data.get(name)
            if linked and account and linked.account_id != account.pk:
                self.add_error(name, "Choose a record belonging to the selected account.")
        return data


class AccountForm(ScopedForm):
    class Meta:
        model = Account
        fields = ["name", "website", "source", "notes"]


class ContactForm(ScopedForm):
    class Meta:
        model = Contact
        fields = ["account", "name", "email", "phone", "job_title"]


class DealForm(ScopedForm):
    class Meta:
        model = Deal
        fields = [
            "name",
            "account",
            "contact",
            "owner",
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
