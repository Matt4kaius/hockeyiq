# HockeyIQ

HockeyIQ is a standalone hockey operations app. Teams can schedule games and tournament weekends, log events and shifts, verify scores, and download score sheets and reports. Every organization has a separate workspace. This build uses its own SQLite database and Stripe configuration.

## Run locally

Use Python 3.9+ with SQLite 3.35+. Install Tesseract with English language data for image OCR and Poppler for PDF OCR.

```sh
python3 server.py create-org "North Stars Hockey" owner@example.com
python3 server.py
```

Open [HockeyIQ](http://127.0.0.1:8765/). Sign in with the owner email, password, and the one-time code printed by the first command. The code approves the first owner's browser. Use **Organization** to create staff invitations and approve or revoke browsers. A returning browser can sign in without an invitation code. Run `python3 server.py recover-owner owner@example.com "North Stars Hockey"` if the owner loses access to approved browsers.

For the earlier local build, back up its SQLite file, point `HOCKEYIQ_DB` at a copy, and add `--import-legacy` to `create-org`. The old workspace is copied into the new organization. This option imports the earlier local schema. AppDeploy production data requires a separate export and migration.

## Organization access

| Role | Access |
| --- | --- |
| Owner | Organization settings, payment portal, people and browser approvals, and all team workflows |
| Organizer | Team setup, roster, scheduling, scoring, and coaching notes |
| Coach | Game status, scoring, and coaching notes |
| Scorekeeper | Game status and scoring |
| Viewer | Read-only team workspace and reports |

A member sees only the organization selected at sign-in. Coach and organizer roles can see coaching notes. Every invitation is email-bound, single-use, and expires in 24 hours. Share codes directly with invitees. The default device limit is four active or pending browsers per user per organization. Set `HOCKEYIQ_DEVICE_LIMIT` to override it.

## Connect a new Stripe account

1. In the new Stripe account, create a dedicated **Sandbox**. Create a HockeyIQ product with a recurring price and configure the Customer Portal. Start with one organization plan. The paid feature in this build is automatic score-sheet OCR, while score tracking and manual transcription are available on the free plan.
2. Store `STRIPE_RESTRICTED_KEY`, `STRIPE_PRICE_ID`, and `STRIPE_WEBHOOK_SECRET` in the deployment host's secret manager. Use a restricted Stripe key from the same environment as the price and signing secret. The key needs Checkout Sessions and Customer Portal Sessions write access, Customers write access, and read access to Subscriptions, Invoices, Invoice Payments, and Charges.
3. Create a Stripe webhook destination for `https://YOUR-HOCKEYIQ-HOST/api/stripe/webhook`. Use API version `2026-11-18.endive`. Subscribe to the events below. Use the signing secret for this specific destination.
4. On a staging deployment with a fresh database, open **Organization → Subscribe** and pay with a Stripe test card. Verify webhook delivery, paid status, automatic OCR, the portal, and cancellation. When switching to live mode, use the live price and secrets with a separate production database. Configure any applicable tax registrations and settings before selling.

```text
checkout.session.completed
checkout.session.async_payment_succeeded
invoice.paid
invoice.payment_failed
customer.subscription.created
customer.subscription.updated
customer.subscription.deleted
customer.subscription.paused
customer.subscription.resumed
charge.dispute.created
charge.refunded
radar.early_fraud_warning.created
```

The app validates the webhook signature and checks the subscription, configured price, and collected invoice payment through Stripe. Payment redirects never grant access. Risk events place the customer on a billing hold for manual review. For Stripe account setup, see [Sandboxes](https://docs.stripe.com/sandboxes), [subscription webhooks](https://docs.stripe.com/billing/subscriptions/webhooks), and [tax on recurring payments](https://docs.stripe.com/billing/taxes/collect-taxes).

## Deploy

Build the included Docker image and run it behind an HTTPS reverse proxy on your own host. Forward the original public Host header and limit the upstream port to the proxy. Set `HOCKEYIQ_ORIGIN` to the exact public HTTPS origin and mount a private persistent volume at `/data` writable by UID 10001. Provide the Stripe values through your secrets manager. The container listens on port 8000 and exposes `GET /healthz`. Use one app instance with this SQLite deployment. Back up SQLite with its online backup API or copy it after stopping writes and checkpointing WAL. Test restores before the first release.

## Scoring, print and offline access

The game workspace can print or download blank and filled US Letter landscape score sheets. A standard sheet has six sections. A long log gets continuation pages to preserve all entries. Team, player, and goalie report cards export separately. In **Attach source**, upload a PNG, JPEG, WebP, or a PDF up to 5 MB and select **Read score sheet**. The first six PDF pages are OCR'd. Review the extracted text before saving. The original stays attached to the game and OCR never changes official totals. For development on loopback, `HOCKEYIQ_DEV_OCR=1` enables OCR without billing.

On an approved browser, turn on **Offline access** in Organization. HockeyIQ stores a copy on the browser for up to eight hours after its most recent successful access check. You can read the workspace, log events, and export PDFs offline. Queued edits sync on reconnect. If another browser changed the workspace, export the pending copy or discard it to load the server's version. Sign-in, approvals, Stripe, OCR, and official verification require a connection. A device revocation takes effect at the next server request, and an unreachable browser can still read a previously authorized offline copy until its access window expires. Enable this only on a trusted browser.

## Release status

The source, local workflow, and deployment packaging are included. The host, HTTPS origin and new Stripe account must be configured before a live release. The first release should validate real Stripe sandbox Checkout and webhooks plus physical or PDF printing on the intended iPad and iPhone browsers.

## Launch a demo

Run `python3 demo.py` from the HockeyIQ directory. Open [the local demo](http://127.0.0.1:8765/). It opens directly to the demo workspace. The demo includes a completed North Stars game with verified totals and printable score sheets, an upcoming tournament game, and a second team.

Each launch creates a fresh temporary demo database. The server listens on this computer only, and billing is disconnected. OCR works locally when Tesseract is installed, with Poppler also required for PDF input.
