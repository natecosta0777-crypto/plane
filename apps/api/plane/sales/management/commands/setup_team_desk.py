# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from plane.db.models import (
    IssueView,
    Label,
    Project,
    ProjectIdentifier,
    ProjectMember,
    State,
    Workspace,
    WorkspaceMember,
    WorkspaceUserLink,
)
from plane.db.models.view import get_default_display_filters
from plane.sales.views import SOURCE


class Command(BaseCommand):
    help = "Set up a private sales desk and product development board in a Plane workspace."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--owner", required=True, help="Email of the existing workspace administrator")

    @transaction.atomic
    def handle(self, workspace, owner, **options):
        ws = Workspace.objects.select_for_update().get(slug=workspace)
        membership = (
            WorkspaceMember.objects.filter(
                workspace=ws, member__email__iexact=owner, member__is_active=True, is_active=True, role=20
            )
            .select_related("member")
            .first()
        )
        if membership is None:
            raise CommandError("The owner must be an active administrator of the selected workspace.")
        actor = membership.member
        for key, code, title in (("sales", "SALES", "Sales Desk"), ("product", "PROD", "Product Development")):
            project = Project.objects.filter(workspace=ws, external_source=SOURCE, external_id=key).first()
            if project:
                if project.network != 0:
                    raise CommandError(f"Review the visibility of {project.name} before continuing.")
                continue
            if (
                ProjectIdentifier.objects.filter(workspace=ws, name=code).exists()
                or Project.objects.filter(workspace=ws, identifier=code).exists()
            ):
                raise CommandError(f"Existing project identifier {code} is already in use.")
            project = Project.objects.create(
                workspace=ws,
                project_lead=actor,
                network=0,
                identifier=code,
                name=title,
                external_source=SOURCE,
                external_id=key,
                description=(
                    f"Sales pipeline and account history: /api/sales-desk/{ws.slug}/"
                    if key == "sales"
                    else "Feature requests, discovery, delivery and releases."
                ),
            )
            ProjectIdentifier.objects.create(workspace=ws, project=project, name=code)
            ProjectMember.objects.create(project=project, workspace=ws, member=actor, role=20)
            groups = (
                [
                    ("Backlog", "backlog"),
                    ("Discovery", "unstarted"),
                    ("In Development", "started"),
                    ("Testing", "started"),
                    ("Released", "completed"),
                    ("Cancelled", "cancelled"),
                ]
                if key == "product"
                else [
                    ("Open", "unstarted"),
                    ("In Progress", "started"),
                    ("Done", "completed"),
                    ("Cancelled", "cancelled"),
                ]
            )
            colors = {
                "backlog": "#64748B",
                "unstarted": "#5B67B0",
                "started": "#B76A22",
                "completed": "#31845C",
                "cancelled": "#797979",
            }
            for index, (name, group) in enumerate(groups):
                state = State.objects.create(
                    project=project, workspace=ws, name=name, group=group, color=colors[group], default=index == 0
                )
                if index == 0:
                    project.default_state = state
                    project.save(update_fields=["default_state"])
            State.triage_objects.create(
                project=project, workspace=ws, name="Triage", group="triage", color="#64748B", is_triage=True
            )
            if key == "product":
                for name in ("Feature", "Bug", "Integration", "Customer request"):
                    Label.objects.create(project=project, workspace=ws, name=name, color="#326B61")
                IssueView.objects.create(
                    workspace=ws,
                    project=project,
                    owned_by=actor,
                    name="Product board",
                    display_filters={**get_default_display_filters(), "layout": "kanban", "group_by": "state"},
                    access=1,
                )
        product = Project.objects.get(workspace=ws, external_source=SOURCE, external_id="product")
        board = IssueView.objects.filter(project=product, name="Product board").first()
        links = {
            "Sales desk": f"/api/sales-desk/{ws.slug}/",
            "Product board": f"/{ws.slug}/projects/{product.pk}/views/",
        }
        if board:
            links["Product board"] += str(board.pk)
        for title, path in links.items():
            if settings.WEB_URL:
                WorkspaceUserLink.objects.get_or_create(
                    workspace=ws, owner=actor, url=settings.WEB_URL.rstrip("/") + path, defaults={"title": title}
                )
            self.stdout.write(f"{title}: {path}")
