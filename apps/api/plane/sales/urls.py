# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from .intake import receive_event, receive_lead, receive_payment
from .phone import availability, phone_desk, receive_call
from .views import desk

urlpatterns = [
    path("votel/desk/", phone_desk, name="votel-desk"),
    path("votel/availability/", availability, name="votel-availability"),
    path("votel/calls/", receive_call, name="votel-calls"),
    path("votel/leads/", receive_lead, name="votel-leads"),
    path("votel/events/", receive_event, name="votel-events"),
    path("payments/stripe/", receive_payment, name="payments-stripe"),
    path("<slug:slug>/", desk, name="sales-home"),
    path("<slug:slug>/<slug:section>/", desk, name="sales-list"),
    path("<slug:slug>/<slug:section>/new/", desk, {"edit": True}, name="sales-new"),
    path("<slug:slug>/<slug:section>/<int:pk>/", desk, {"edit": True}, name="sales-edit"),
]
