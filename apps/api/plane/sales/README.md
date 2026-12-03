# Team sales desk and product board

This fork adds a session-authenticated sales desk to Plane and a separate native product Kanban board. The CRM stores its accounts, contacts, opportunities and activities in the Plane PostgreSQL database. Both projects use private project membership.

## Activate on a self-hosted deployment

Build and deploy the API, migrator and workers from the same fork revision. The repository's root Compose file builds these services from source. Apply migrations and create the team workspace using Plane's normal onboarding. With the existing workspace slug and its administrator's email, run from the deployment directory:

```sh
docker compose exec api python manage.py migrate
docker compose exec api python manage.py setup_team_desk --workspace "$WORKSPACE_SLUG" --owner "$WORKSPACE_ADMIN_EMAIL"
```

Setup prints both URLs and, when WEB_URL is set, adds them to the administrator's home quick links. Repeating setup preserves existing records and board edits. Add each team member through Plane's workspace and project membership controls. Sales desk access requires active member or administrator status in both the workspace and the private Sales Desk project. Product membership is assigned independently.

## Sales workflow

Start with an account, add its contacts, then create a deal for the service being sold. Assign an owner, amount in USD, next action and follow-up date. The dashboard totals open and won deal value separately and shows overdue or due-today follow-ups and activities. Open the account to see its contacts, deals and activity history together.

Stage changes create dated history entries. Closing a deal requires an outcome note. Winning creates a delivery handoff task for the deal owner. Calls, emails, meetings and audits can be logged manually. Use the product board for feature ownership, priorities, target dates, discussion and release tracking.

## Clients and products

Use Products to maintain the catalog. A deal can include several products. The deal value is counted once in the sales pipeline. A won deal moves a prospect or former client into onboarding. Use Clients to manage onboarding, active and former relationships, or enter clients whose purchases predate the CRM.

Each client record lists purchased products, contacts, deals and activities. Each product shows related deals and purchasing accounts. Members who also have access to Product Development can select a development module on a product and follow it to the team's work items. Private development links follow the product project's membership.

The upgrade preserves earlier deals and their original service descriptions. Recorded services become catalog entries marked Unclassified and existing won accounts enter the client directory.
