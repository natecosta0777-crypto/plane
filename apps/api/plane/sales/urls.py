# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from .views import desk

urlpatterns = [
    path("<slug:slug>/", desk, name="sales-home"),
    path("<slug:slug>/<slug:section>/", desk, name="sales-list"),
    path("<slug:slug>/<slug:section>/new/", desk, {"edit": True}, name="sales-new"),
    path("<slug:slug>/<slug:section>/<int:pk>/", desk, {"edit": True}, name="sales-edit"),
]
