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

## Votel phone desk

Set `VOTEL_WORKSPACE_SLUG`, `VOTEL_ROUTING_TOKEN` and `VOTEL_INTAKE_TOKEN` in the API host's private environment. Generate separate random service tokens and configure their matching protected credentials in Votel. Deploy the API and apply the sales migration. The private Sales Desk navigation then includes **Phone desk**. A staff-scoped Votel menu can open `/api/sales-desk/votel/desk/` on the CRM domain in a new tab. Members use their Plane session.

All active members of the private Sales Desk can see the roster. To include other employees, set `VOTEL_STAFF_DOMAIN` to the company email domain. Active non-guest workspace members with a verified company email then see the same roster and can take calls after an administrator provisions their destination. This grants phone-desk access only. Call records stay inside the private Sales Desk. A Sales Desk administrator assigns verified forwarding numbers under **Manage forwarding destinations**. After a destination is assigned, that person turns their own forwarding on for a shift or off immediately. Each shift expires automatically. The shared roster refreshes every 20 seconds and omits telephone numbers. For Votel installations with static forwarding nodes, map the member's vetted branch before provisioning their destination.

The Votel service uses two endpoints under `/api/sales-desk/votel/`.

- `GET availability/?call_id=<provider call ID>` with the routing bearer credential returns `{"available": false}` or an available rep's `rep_email` and `phone` with `available` set to true. Repeated calls with the same ID reuse the assignment while the rep remains available. New calls rotate by least recently offered. In the voice flow, an error, missing data, expired shift, failed transfer or missing keypress should resume AI qualification.
- Availability also accepts a JSON `POST` with `{"call_id": "..."}`. Use this when the query editor cannot URL-encode the provider ID. In the Votel variable picker select **Steps → Trigger (Inbound Call) → call_id** for routing and **Steps → Trigger (Call Ended) → call_id** for intake. Compare both values on the same test call before activation.
- `POST calls/` with the intake bearer credential takes one final JSON report per inbound call. Supply the provider's `call_id`, an `outcome` of `qualified`, `incomplete`, `transferred`, `missed` or `non_sales`, and any collected `name`, `company`, `phone`, `email`, `service`, `need`, `role`, `timeline`, `budget`, `callback_time`, `summary` and boolean `follow_up`. Send unknown strings as empty. A successful first write returns 201; replay returns 200 with the original activity ID. Retry transient errors with the same ID.
- An assigned rep with private Sales Desk membership owns the call. When there is no active assigned rep, the private project lead or an active project member owns it. Confirmed qualification with contact details and requested follow-up creates a contact, deal and follow-up task. Missed or incomplete calls without permission for follow-up generate an internal review task. Report the final call once intake data is available. Use the stable provider call ID across the availability lookup and the final report.


## Inbound leads, events and payments

Three more endpoints let an upstream system write into the desk. All three are
idempotent: send the same thing twice and it is recorded once.

Leads and events use the same `VOTEL_INTAKE_TOKEN` bearer credential as the call
intake. Payments are authenticated by Stripe's own signature instead, so set
`STRIPE_WEBHOOK_SECRET` to the signing secret of the webhook endpoint you create
in Stripe. Without it the payment endpoint returns 503 and records nothing.

- `POST votel/leads/` takes one new lead: a required `external_id` and `source`,
  plus any of `name`, `company`, `email`, `phone`, `role`, `service`, `tag`,
  `owner` and `notes`. A lead needs an email or a phone number, or it is
  rejected: there would be no way to answer it. The account is matched on a
  known contact's email before a new one is created by name, and the contact is
  matched on phone first, then email, never on name. A first write returns 201
  with the deal id; a replay returns 200 and the original id.
- `POST votel/events/` moves an existing deal and logs what happened. Send the
  deal's `external_id`, an `event_id` unique to that event, and any of `tag`,
  `kind`, `subject` and `notes`. The tag sets the stage and is kept verbatim on
  the deal, so the reason behind a stage survives the mapping. A deal only ever
  moves forward, and a won or lost deal is never reopened by a late event.
- `POST payments/stripe/` records a payment against an order. Point a Stripe
  webhook at it for `checkout.session.completed`, `invoice.paid`,
  `invoice.payment_failed` and `charge.refunded`; anything else is acknowledged
  and ignored. A payment with no matching order creates one, attributed to the
  customer's email, in the currency Stripe reports. Signatures older than five
  minutes are refused.

  Test-mode events are acknowledged and discarded, so the Stripe dashboard shows
  a healthy endpoint while nothing a test payment does can reach the revenue
  figures. Switch the webhook to live mode when real money starts moving.

  A charge against a subscription the account has already paid on is recorded as
  a renewal; a fresh purchase by an account that has paid before is an upsell;
  anything else is new business. Without that distinction a monthly retainer
  would be counted as an upsell every month.
