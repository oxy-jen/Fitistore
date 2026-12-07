# FityStores Flask Shop

FityStores is a mobile-first Flask e-commerce starter for a small Kenyan merchandise shop. It uses server-rendered pages, SQLite, local image uploads, owner-managed prices and stock, and WhatsApp as the customer enquiry channel.

The app is intentionally honest about manual selling: a WhatsApp message is an enquiry, not proof of payment, delivery, or confirmed stock.

## Architecture

```text
FityStores/
  app/
    __init__.py              Application factory, CLI setup, error handlers
    extensions.py            SQLAlchemy, LoginManager, CSRF extension objects
    models.py                Database tables and relationships
    public/routes.py         Home, shop, product detail, cart, checkout, reviews, SEO files
    admin/routes.py          Login, dashboard, products, inventory, orders, reviews, settings
    services/                Cart validation, order creation, inventory, formatting, WhatsApp links
    templates/               Jinja2 pages and partials
    static/css/style.css     FityStores design system
    static/js/               Mobile menu and localStorage cart
    static/images/           Local logo and placeholder artwork
    static/uploads/          Local development product image uploads
  tests/                     Pytest tests
  config.py                  Development and test configuration
  requirements.txt           Python dependencies
  wsgi.py                    Gunicorn web entry point
  manage.py                  Flask CLI entry point (no web-only initialization)
```

## Database Design

Main models:

- `AdminUser`: protected owner account with hashed password.
- `Category`: owner-managed catalogue groups seeded with FityStores categories.
- `Product`: product details, price in cents, previous price, stock, low-stock threshold, active/featured flags, sizes and colours.
- `ProductImage`: uploaded image metadata.
- `ProductVariant`: future-ready size/colour stock records.
- `InventoryMovement`: stock adjustment audit trail.
- `Order` and `OrderItem`: saved checkout enquiry with price snapshots.
- `Review`: moderated customer review submissions.
- `ShopSettings`: WhatsApp number, collection, delivery, payment, and display settings.

Money is stored as integer cents to avoid floating-point rounding problems.

## Windows PowerShell Setup

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and set a private `SECRET_KEY`, `ADMIN_USERNAME`, and `ADMIN_PASSWORD`. Add `SHOP_WHATSAPP_NUMBER` only when the owner has a real business number in international format.

Initialize the database:

```powershell
flask --app manage.py init-db
```

Create an admin manually instead of storing a password in `.env`:

```powershell
flask --app manage.py create-admin owner
```

Run locally:

```powershell
flask --app wsgi.py run
```

Open `http://127.0.0.1:5000`.

## Testing

```powershell
pytest
```

The tests use an in-memory SQLite database and separate sample data. They are not real orders or real sales.

## Product Images

Product image uploads use Cloudinary in production. Legacy sample images and local development files may still live in `app/static/uploads`, but ordinary Render files are not durable across deploys or restarts. Do not upload private address information or payment screenshots.

## Deployment Notes

Free-tier hosting changes over time, so verify current limits before choosing a provider. Look for support for Python apps, environment variables, persistent database storage, and persistent uploaded media. SQLite is acceptable for local learning and very low traffic, but PostgreSQL is the safer path if orders and concurrent admin activity increase.

Never enable debug mode in production, never commit `.env`, and back up the database before changes.

## Customer Email

Email Studio supports visual email blocks, saved templates, drafts, recipient previews, test sends, and manually confirmed customer sends. See the [Email Studio guide](docs/email-studio-guide.md) for the full workflow and the difference between saving, previewing, testing, and sending.

## PWA and Android

FityStores supports browser installation as a Progressive Web App. Android Trusted Web Activity generation, signing, Digital Asset Links, build steps, and outstanding release requirements are documented in [PWA and Android TWA](docs/pwa-android.md).

## Implementation Checklist

- Complete app factory and module structure: done.
- Owner-controlled products, prices, stock, images: done.
- Public home, shop, product detail, cart, checkout, contact, about, reviews: done.
- Server cart validation and encoded WhatsApp links: done.
- Admin login, products, inventory, orders, review moderation, settings: done.
- No fake products, prices, stock, reviews, or phone number: done.
- Tests for public pages, filtering, cart validation, WhatsApp, admin auth, stock, reviews: done.
- Production deployment still requires owner configuration and host-specific testing.


## Catalogue and Inventory Upgrade

Run the initializer after pulling these changes so existing SQLite databases receive the `sku` column, starter categories/products, and local sample product artwork:

```powershell
flask --app manage.py init-db
```

The starter catalogue uses confirmed prices only: bonnet KSh 120, ankle socks KSh 40, and hair bands at KSh 10, KSh 50, and KSh 60. Shower caps, underwear/panties, vests, boxers, and shoes are created as inactive owner-completion drafts so their prices are not invented.

Admin product management is available at `/admin/products`. Administrators can search/filter inventory, add products, upload one or more product images, preview selected images, choose a primary image, remove images, update stock, mark products sold out, hide products, or delete products with confirmation. Each saved image also has independent, non-destructive crop controls and live previews for standard product cards and Shop page cards. Offers, Mamba, and compact/related card layouts keep their existing image presentation.

The shop page uses `/api/products` for paginated infinite scrolling. Search, category filters, and sorting are preserved while more products load.
## Cloudinary Product Images

Production product photos are stored in Cloudinary so they survive Render deploys and restarts. Create a Cloudinary account, open the dashboard, and copy the cloud name, API key, and API secret into Render environment variables:

```text
CLOUDINARY_CLOUD_NAME
CLOUDINARY_API_KEY
CLOUDINARY_API_SECRET
```

Keep these values private. Do not commit them to GitHub or paste them into issue threads.

Set the Render Start Command to:

```bash
gunicorn --bind 0.0.0.0:$PORT --worker-class gthread --workers 1 --threads 50 wsgi:app
```

Do not use `flask --app manage init-db && gunicorn wsgi:app` in production. `init-db` is only for local SQLite setup. The `wsgi:app` web entry point initializes the Media Showcase feature at web-server startup. Flask CLI commands use `manage:app` and skip that web-only initializer. It creates only missing showcase tables and indexes under a PostgreSQL advisory lock, without seeding or resetting production data.

The app needs two compatible columns on `product_image`: `storage_backend` and `cloudinary_public_id`. Existing filename records remain readable. New admin uploads and online image imports require Cloudinary to be configured; otherwise the admin receives a clear error and the product is not falsely saved with a missing image.

Crop profiles are stored in the additive `product_image_crop` table; original image files and existing product-image records are not rewritten. The web entry point creates this table automatically under the same serialized startup initialization used for other optional storefront features. If setting it up explicitly from a CLI app, run the idempotent command:

```bash
python -m flask --app manage:app migrate-product-image-crops
```

Production PostgreSQL schema changes are not run automatically during Gunicorn startup. After backing up the Render database and deploying the code, apply the focused Cloudinary schema migration once. The migration is idempotent and safe to rerun:

```bash
cd /opt/render/project/src && python -m flask --app manage:app migrate-cloudinary-schema
```

If Render Shell is not available, run the SQL in `migrations/20261013_cloudinary_product_image_columns.sql` through Render's PostgreSQL query console or another trusted PostgreSQL client connected to the production database:

```sql
ALTER TABLE product_image
  ADD COLUMN IF NOT EXISTS storage_backend VARCHAR(20) NOT NULL DEFAULT 'local';

ALTER TABLE product_image
  ADD COLUMN IF NOT EXISTS cloudinary_public_id VARCHAR(255);
```

Do not run `init-db` against production PostgreSQL. It is reserved for local SQLite setup.

### Customer support chat

Only signed-in customers can open a support conversation; names are collected
for the chat without changing the account profile.
Staff use the admin-only inbox at `/admin/support/`; replies and conversation
history are persisted in the application database. The inbox includes closed
conversations in a separate filter, and email links open their conversation
directly. A fast, scripted FityStores assistant guides customers through common
order, payment, delivery, return, and product questions. Customer care is
notified after the first message; customers can request an agent only if the
self-service flow does not resolve their question.
Visitors can create or access an account using the existing email verification
flow (Google sign-in remains available). Category-specific suggested questions
help customers describe their request. Names are saved on the support
conversation, not copied into the customer's profile. The initial customer
message is saved immediately while the admin alert is dispatched in the
background, so mail-provider latency does not hold up the chat. The alert goes
to `oxygenvessels@gmail.com` by default (`SUPPORT_EMAIL` can override it) and
links directly to the chat using `PUBLIC_BASE_URL`. Set
`MAIL_FROM_ADDRESS=orders@fitystore.top` and verify that sender with the
configured provider; failed or deferred alerts remain in the outbox for retries.
The chat includes a settings menu for account access, transcript download,
maximizing the widget, and optional browser notifications. Customers and agents
can exchange PDF, PNG, JPG, WEBP, TXT, and CSV attachments up to 3 MB; files
are stored privately in the application database and downloadable only by the
conversation owner or a signed-in support administrator. Large images are
resized and compressed on the device when supported, and image previews are
served in a smaller format; PDF and text files can be opened inline with the
original download link kept as a fallback. The animated
agent-connection indicator appears only after a customer explicitly requests
customer care.

The support tables are additive and are not created automatically at web-server
startup. Back up the production database, deploy the code, then run this command
once from the application directory:

```bash
python -m flask --app manage:app migrate-support-chat-schema \
  --confirmation "APPLY SUPPORT CHAT MIGRATION" \
  --backup-confirmation "I HAVE A VERIFIED RESTORABLE BACKUP"
```

Re-run the same command after deploying later support-chat schema additions;
it adds any missing chat-name or agent-escalation columns and the private
attachment table without replacing existing conversations.

### Support bot training centre

Support managers can open **Support inbox → Knowledge** to manage draft,
active, and archived FAQs; review redacted unanswered questions; convert them
to draft FAQs; merge duplicates; label assistant answers; create redacted
training drafts; link related or conflicting knowledge; test retrieval; and
review interaction metrics. While a question, variation, keyword, or answer is
being drafted, the live preview shows matching FAQ entries and their answers,
keyword overlap, possible answer conflicts, and similar unanswered questions
with their recorded occurrence counts. Similarity is a review aid rather than
an automatic approval or conflict decision. Knowledge trainers can use the
same preview while reviewing unanswered questions and redacted bot
interactions, label answer quality, and create draft FAQs from either source.
Trainer-created content still requires manager approval before it can affect
customer replies; manager-only settings, publishing, and trainer access controls
remain restricted. Trainers can select an action for each FAQ:
show live product cards, start the existing verified order lookup, offer
a customer-care handoff, or show a click-to-call link. Handoffs and calls remain
customer-initiated; order details still require verification. Only active FAQs
are used for answers. Product prices, variants, stock, delivery settings, and
order/payment status continue to use the store's live records and existing
verification rules. CSV imports accept an optional `action` column; older
eight-column files default to answer-only.

The intelligence schema is a separate additive migration. Back up the target
database, verify the target and that the backup can be restored, then run:

```bash
python -m flask --app manage:app migrate-support-bot-intelligence-schema \
  --confirmation "APPLY SUPPORT BOT INTELLIGENCE MIGRATION" \
  --backup-confirmation "I HAVE A VERIFIED RESTORABLE BACKUP"
```

The command refuses to proceed without both exact confirmations, checks that
the established support-chat tables exist, and does not recreate or replace
them. It applies the existing intelligence migration and the additive
`20261204_support_bot_canonical_knowledge.sql` and
`20261205_support_bot_multi_intent.sql` migrations without changing FAQ IDs,
answers, or action types. Existing FAQ records become canonical intents;
their primary questions and legacy variations are backfilled as individually
reviewable variations. The migration also adds approval metadata, an audit
trail, a resolved-intent reference, and per-segment multi-intent investigation
details for new interactions. It is idempotent and does not run at application
startup. Multi-intent details preserve the original wording with sensitive
values redacted for trainers; trainer access remains separate from customer
conversation access.

After applying it, verify the expected data and schema on the same target
database:

```sql
SELECT COUNT(*) AS faq_intents FROM support_bot_faq;
SELECT COUNT(*) AS canonical_variations FROM support_bot_faq_variation;
SELECT COUNT(*) AS knowledge_audit_events FROM support_bot_knowledge_audit;
SELECT COUNT(*) AS resolved_interactions
FROM support_bot_interaction
WHERE resolved_faq_id IS NOT NULL;
SELECT COUNT(*) AS multi_intent_interactions
FROM support_bot_interaction
WHERE resolution_details IS NOT NULL;
```

For production, take and verify a restorable backup, confirm the database
target, deploy the application, then run the exact confirmed migration command
above. Do not run it against production without that backup and explicit
operational approval.
Embeddings and response generation are optional, disabled by default,
and use the `SUPPORT_BOT_*` environment settings shown in `.env.example`.
Lexical retrieval and approved answer templates work without an external
provider. Configure only trusted HTTPS endpoints and set response generation
on in the Knowledge settings after testing it in the retrieval playground.
Generated text is accepted only when it exactly matches a retrieved approved
answer; unapproved paraphrases fall back to the stored response.

The multi-agent support extension has a separate additive migration. Run it
after the support-chat schema is ready, only after confirming the target
database and a verified restorable backup:

```bash
python -m flask --app manage:app migrate-support-platform-schema \
  --confirmation "APPLY SUPPORT PLATFORM MIGRATION" \
  --backup-confirmation "I HAVE A VERIFIED RESTORABLE BACKUP"
```

The migration requires the existing administrator username `owner`, promotes
that account to Super Admin, and adds support roles, agent invitations,
profiles, internal notes, ratings, and audit records without replacing
conversations or other business data. It does not run at application startup.
Super Admins can invite agents from **Support inbox → Team**; agents activate
from their emailed link after the administrator assigns their login username.
Agents choose their password during activation and can sign in through the
existing admin login using that username (or their invitation email).
Support-agent accounts are limited to the support inbox and support profile
routes, not general admin or Design Studio pages. Support managers can remove an
agent from the team; this disables their login, releases their email and
username for a new invitation, returns assigned chats to the queue, and retains
historical transcripts and audit records. Re-run the support-platform migration
after deploying this schema addition.

The migration rejects Render SQLite databases and requires the configured
PostgreSQL database. Keep the Render web service on the single Gunicorn
`gthread` worker and bounded thread pool shown above: the Socket.IO server uses
in-process sessions and rooms, so multiple workers would break live events.
The chat clients establish Socket.IO over polling first and upgrade to
WebSockets when available. Message history also has a one-second HTTP polling
fallback, so messages remain visible if the WebSocket upgrade is unavailable.

To migrate legacy local image files that are still present on the machine running the command, run this explicit one-off command after the schema migration:

```bash
cd /opt/render/project/src && python -m flask --app manage:app migrate-product-images
```

The migration skips sample images and records already migrated, uploads only files it can actually read from `UPLOAD_FOLDER`, and updates each database record only after Cloudinary upload succeeds. It does not delete local originals. If Render no longer has the old uploaded files, the original image bytes cannot be recovered from the saved filename alone; those products remain identifiable in the command output and should be re-uploaded manually from the admin product form.
If product photos were migrated on a local database but the live Render site still shows sample SVGs, the Render PostgreSQL rows probably still lack `cloudinary_public_id` values. A local migration does not update the production database. Use an explicit mapping backfill instead of seeding or resetting production:

1. On the database that already has the correct Cloudinary IDs, export a mapping:

```powershell
python -m flask --app manage:app export-product-image-map --output product-image-map.csv
```

2. Put that mapping file somewhere available to the Render environment or run the command from a trusted machine configured with Render's production `DATABASE_URL` and Cloudinary env vars. First run a dry run:

```bash
python -m flask --app manage:app backfill-cloudinary-image-ids --mapping product-image-map.csv --ignore-filename
```

3. If the dry run reports the expected rows and no unexpected failures, apply it:

```bash
python -m flask --app manage:app backfill-cloudinary-image-ids --mapping product-image-map.csv --ignore-filename --apply
```

The backfill command updates only `product_image.cloudinary_public_id` and `product_image.storage_backend`. It does not upload assets, delete records, seed products, change prices, change stock, or touch orders/customers. It is idempotent: already-mapped rows are skipped. Use `--ignore-filename` when production still has `sample-*.svg` filenames but the mapping came from a local database with real uploaded filenames. If a mapping row matches multiple production image rows, it fails that row instead of guessing.


Before applying the PostgreSQL schema migration in Render, create or confirm a recent database backup in the Render dashboard. Record the backup timestamp. After the migration, verify the two columns exist without inspecting sensitive data:

```sql
SELECT column_name, is_nullable, column_default
FROM information_schema.columns
WHERE table_name = 'product_image'
  AND column_name IN ('storage_backend', 'cloudinary_public_id')
ORDER BY column_name;
```

Expected result: `storage_backend` is `NO` for nullable with a default containing `local`; `cloudinary_public_id` is nullable. You can also verify existing rows were preserved with:

```sql
SELECT COUNT(*) FROM product_image;
```

Compare the count with the count before the migration if you captured it during backup verification.

To verify deployment, open `/admin/products`, edit a product, upload a small jpg/png/webp/gif, save, and confirm the thumbnail appears in the admin list, home/shop cards, and product detail page. If migration or upload fails, keep the database as-is, check the Render environment variables, rerun `migrate-product-images` for legacy files, or re-upload the affected product photos manually.

## Product details and variants

The admin product editor supports optional structured product information, ordered image-and-copy story sections, and per-variant description overrides. Story sections reuse product-gallery images, with admin-managed headings, explanations, image alt text, captions, and placement. Existing product, variant, image, inventory, cart, checkout, and order records remain in their current tables. The additive `migrate-product-details-schema` command creates only `product_details`, `product_variant_details`, and `product_content_section`; it requires the existing `product`, `product_variant`, and `product_image` tables and validates all three new tables. It does not populate, rewrite, or delete catalogue or order data. Storefront pages continue to work when the optional tables have not been installed, and the admin form reports that the feature needs setup.

For local development, create or update the development database explicitly before using the optional fields:

```powershell
python -m flask --app manage:app migrate-product-details-schema
```

For a production PostgreSQL database, first confirm the target and verify a recent backup using the production database safety steps below. Then run the same command from the deployed Render service environment; rerunning it safely creates the story-section table if the earlier two-table version was already installed. The migration is repeatable, takes a transaction-scoped PostgreSQL advisory lock, and reports an error rather than altering an incomplete existing feature table. Do not run `init-db` on production; no production migration is run automatically by application startup.

## M-Pesa Daraja STK Push

Checkout supports **M-Pesa Express** (STK Push) and **Send Money**. Each method displays only its own fields: Express asks for the phone number that receives Safaricom's payment prompt; Send Money shows the store's number and asks for payer name, payment phone, and an optional transaction code or screenshot. Manual payment details are set in the admin shop settings, not Render environment variables. Never enter or store a customer's M-Pesa PIN.

Create a Safaricom developer account at [Daraja](https://developer.safaricom.co.ke/), create a sandbox app, and enable the Lipa na M-Pesa Online/STK Push product. Copy the sandbox app's consumer key and consumer secret, and use the shortcode and passkey provided in the sandbox test credentials. In Render, open the web service's **Environment** settings and add:

```text
DARAJA_ENVIRONMENT=sandbox
DARAJA_CONSUMER_KEY=<from your Daraja sandbox app>
DARAJA_CONSUMER_SECRET=<from your Daraja sandbox app>
DARAJA_BUSINESS_SHORT_CODE=<sandbox shortcode from Daraja test credentials>
DARAJA_PASSKEY=<sandbox passkey from Daraja test credentials>
DARAJA_CALLBACK_URL=https://<your-public-domain>/api/payments/daraja/callback
DARAJA_TRANSACTION_TYPE=CustomerPayBillOnline
```

Use the public HTTPS domain connected to this Render service in `DARAJA_CALLBACK_URL`; Safaricom must be able to reach it. If this variable is omitted, set `PUBLIC_BASE_URL` to that same public domain and the app builds `/api/payments/daraja/callback` automatically. `DARAJA_TRANSACTION_TYPE` is `CustomerPayBillOnline` for a PayBill shortcode or `CustomerBuyGoodsOnline` for a Till. For production, Safaricom must onboard the business and provide production credentials, shortcode, and passkey; switch `DARAJA_ENVIRONMENT=production` only after that approval. Add secrets directly in Render, never commit them or paste them into chat. The account reference is generated per order, so no reference environment variable is needed.

Daraja responses are stored on `PaymentAttempt`; successful receipts are stored on `PaymentTransaction`. Each checkout carries a unique idempotency key persisted before the STK request, so resubmitting the same checkout does not issue another push. Successful callbacks must match both Daraja request IDs and the recorded order total, phone, receipt, and transaction time before an order is marked paid. Unmatched or invalid callbacks never create a verified transaction. The per-order reference is sent as the STK account reference. The tracking page and checkout receipt display the stored payment state; a prompt with no callback for 150 seconds is marked cancelled locally. Sandbox timeout/failure testing should use Daraja test phone numbers and cancellation; real PINs must not be stored or logged.

## Map-based delivery tracking

Nearby-delivery checkout collects a structured address and a customer-selected map pin. Customers can view the destination and FityStores-recorded position updates on their private tracking page. Staff add a labeled map position from `/admin/orders`; updates are manual and do not represent live rider GPS or a road-routing service. OpenStreetMap provides the map tiles.

The customer account includes an address book for saved door-delivery addresses and customer-selected pickup points. The location picker searches OpenStreetMap place data and displays the results on the map; it does not require a Google Maps API key. Coordinates are stored as hidden form values and are never requested as manual input.

The additive `migrate-order-tracking-schema` command adds delivery address fields and the order-location update table without rewriting existing orders. Run it before deploying code that uses map tracking:

```powershell
python -m flask --app manage:app migrate-order-tracking-schema
python -m flask --app manage:app migrate-customer-address-book-schema
```

The command is repeatable for local SQLite and PostgreSQL. On Render, run it against the configured PostgreSQL database before the new application version starts; schema changes are not applied automatically at web-server startup. For a fresh local database, `init-db` also creates the new schema.

## Customer accounts and email

The existing `AdminUser` table and admin authentication remain separate. Customer accounts use `CustomerAccount`; customer sessions have prefixed IDs and the admin blueprint rejects customer identities. Existing guest checkout and WhatsApp ordering remain available. Only orders submitted while signed into a verified customer account are linked to that account. Older guest orders are not automatically claimed by email or phone matching.

### Database setup

The CLI app (`manage:app`) does not create or alter database tables automatically. For a new local SQLite store, run `python -m flask --app manage:app init-db` explicitly; this command can seed starter data and is for a fresh local store only. Do not run it on Render. The customer/email migration creates the customer/account, consent, cart, outbox, Email Studio template and draft tables and adds the required account, outbox, and retry fields. `check-customer-email-schema` is read-only and reports missing tables, columns, indexes, uniqueness constraints, and foreign keys. The migration validates the resulting schema; SQLite uses a transaction, while PostgreSQL uses an advisory lock and transaction. An incomplete existing feature table causes an error rather than a destructive repair.

For Render PostgreSQL, use the migration commands as the web service's **Build Command** so the schema is ready before the new app version starts. Set **Settings > Build & Deploy > Build Command** to:

```text
pip install -r requirements.txt && python -m flask --app manage:app migrate-customer-email-schema && python -m flask --app manage:app migrate-customer-notifications && python -m flask --app manage:app migrate-order-tracking-schema && python -m flask --app manage:app migrate-customer-address-book-schema && python -m flask --app manage:app migrate-payment-security-schema
```

This uses the same existing `DATABASE_URL` as the app; no external URL, additional CA variable, GitHub secret, or shell session is required. The commands are repeatable and do not seed products or reset data. The customer-notification migration also records the current terms version and publishes an in-app Terms and Conditions notice to active customers if that version changed; it does not send email. Customer-notification setup is also retried idempotently at web startup. The customer/email, order-tracking, and customer-address migrations validate their tables; the customer-notification migration validates its required tables and columns. These migrations take PostgreSQL advisory locks; the order migrations only add delivery-location fields and tables. If the database URL is missing or points to SQLite on Render, a migration fails the build instead of silently initializing an ephemeral database. A failed migration prevents that deploy; if a later deploy step fails after an additive transaction committed, the prior app version can continue using the preserved existing data and the next build safely rechecks the schema.

When the legal Terms and Conditions content changes, update `TERMS_ACCEPTANCE_VERSION` in `app/customer/routes.py`; the next migration or web startup publishes one in-app notice per active customer for that version transition.

The `20261017_customer_accounts_email.sql` and `20261027_email_studio.sql` migrations add customer identity, consent, cart, email history, templates and drafts. They do not delete or recreate existing orders, products, inventory, payments, images, or admin records. All configured commands are repeatable, so ordinary redeploys need no extra manual migration command once the Render Build Command is updated. The payment security migration only adds a nullable unique STK idempotency key; existing payment records are preserved. Referral/review/cart-counter changes remain separate (`migrate-postgresql-feature-schema`); Cloudinary columns use `migrate-cloudinary-schema`.

The guarded GitHub Actions workflow remains an optional manual fallback. It is not needed when the Render Build Command above is configured. No production migration is run by this repository change.

#### Production database safety

Do not run a migration until you have confirmed the destination database and verified a backup. Never paste a database URL or password into a ticket, terminal transcript, or source file. For a Render PostgreSQL database, run `pg_dump` from a trusted computer using the database's external host, port, database name, and username; allow `pg_dump` to prompt for the password. Save the custom-format backup outside the repository and verify it with `pg_restore --list` before proceeding:

```powershell
pg_dump --host YOUR_RENDER_EXTERNAL_HOST --port YOUR_RENDER_PORT --username YOUR_DATABASE_USER --dbname fity --format=custom --file fity-before-schema-change.dump
pg_restore --list fity-before-schema-change.dump
```

The Render Free PostgreSQL database used by this project is scheduled to expire on November 12, 2026. Treat that date as a data-retention deadline: make and verify an independent backup and arrange an approved database migration before expiry. Do not use `init-db` on a production database. Run the read-only preflight against the target first, take the backup, then run only the explicitly approved migration. Afterward, run the preflight again and confirm all required tables and constraints are complete. No production migration or backup is performed by this repository documentation.

### Email provider setup

Configure a transactional provider and a sender address that the provider has verified. For Render Free, use Brevo or Resend over HTTPS; Render Free blocks outbound SMTP ports 25, 465, and 587. The application supports `MAIL_PROVIDER=brevo`, `MAIL_PROVIDER=resend`, and `MAIL_PROVIDER=smtp`:

```text
MAIL_PROVIDER=brevo
BREVO_API_KEY=<Brevo API key stored as a secret>
RESEND_API_KEY=<only needed when MAIL_PROVIDER=resend>
MAIL_FROM_ADDRESS=<provider-verified sender>
MAIL_FROM_NAME=FityStores
MAIL_REPLY_TO=<real inbox the business monitors>
MAIL_SERVER=<provider SMTP host>
MAIL_PORT=587
MAIL_USERNAME=<provider username>
MAIL_PASSWORD=<provider password>
MAIL_USE_TLS=1
MAIL_USE_SSL=0
MAIL_FROM_VERIFIED=1
PUBLIC_BASE_URL=https://fitystore.top
```

For MAIL_PROVIDER=brevo, only BREVO_API_KEY and the verified sender settings are needed; this sends through Brevo HTTPS API. MAIL_SERVER, MAIL_PORT, MAIL_USERNAME, MAIL_PASSWORD, MAIL_USE_TLS, and MAIL_USE_SSL can remain unset or unchanged because Brevo does not use SMTP. RESEND_API_KEY is needed only for MAIL_PROVIDER=resend. Resend remains available with MAIL_PROVIDER=resend and RESEND_API_KEY. If using SMTP on a host that allows it, choose exactly one encrypted transport: MAIL_USE_TLS=1 for STARTTLS (typically port 587), or MAIL_USE_SSL=1 for implicit TLS (typically port 465). Never enable both or disable both. Set MAIL_FROM_VERIFIED=1 only after the provider verifies the sender/domain. support@fitystore.top, orders@fitystore.top, and hello@fitystore.top are naming examples only; this project does not create mailboxes, aliases, or forwarding. A sender identity can send mail but does not itself receive replies. Configure MAIL_REPLY_TO to an inbox that exists and is monitored. Buying the domain alone does not include email hosting. Set PUBLIC_BASE_URL=https://fitystore.top in Render so verification links and Google callbacks use the canonical HTTPS host regardless of proxy headers. After environment changes, save and redeploy or restart the web service.

Follow the provider's current DNS instructions to publish SPF and DKIM. Add a DMARC policy for `fitystore.top` and monitor aggregate reports before tightening enforcement. DNS is not changed by this application. Provider plans, free quotas, costs, and setup requirements change; check the selected provider before relying on a free tier.

The admin Customer email page shows provider configuration and message statuses. A `sent` status means the selected provider accepted the message; it does not prove inbox delivery. The authenticated Brevo webhook can update matching outbox records to delivered, bounced, or complained; hard bounces, invalid addresses, and complaints suppress marketing. Soft bounces are recorded as bounced but do not automatically suppress. Webhook events are safe to repeat. Email sending is synchronous and intended for low volume; large sends may exceed a web-host request timeout. Email failures do not roll back committed orders or payment records.

### Google sign-in setup

Install the pinned dependencies from requirements.txt, create an OAuth Web application client in Google Cloud, and place its client ID in GOOGLE_CLIENT_ID in Render. The callback is built from PUBLIC_BASE_URL plus the /account/google route. With the production setting, configure this exact origin and redirect URI:

Authorized JavaScript origin: https://fitystore.top
Authorized redirect URI: https://fitystore.top/account/google

The Google link flow uses a JavaScript callback and posts the credential to /account/google/link; it does not use another Google redirect URI. If PUBLIC_BASE_URL or GOOGLE_CLIENT_ID changes, update Google Cloud to match and redeploy or restart Render.

Also authorize `fitystore.top` in the Google consent/branding configuration. No client secret is used by this Google Identity Services ID-token flow; do not add one to the app. The server verifies the ID token signature, audience, issuer and expiry with `google-auth`, checks `email_verified`, and uses `sub` as the Google identity. Automatic Google registration is limited to Gmail or verified Google Workspace addresses. Existing email accounts are never silently linked; the customer must sign in first and link the matching verified Google address from the account page.

The integration stays unavailable until `GOOGLE_CLIENT_ID` and the `google-auth` package are configured. Google setup/reference: <https://developers.google.com/identity/gsi/web/guides/verify-google-id-token>.

### Safe manual test

1. In a test/local environment, leave real SMTP credentials empty and keep the test database. The app records email as `not_configured` instead of sending it.
2. Register a customer with an unused email and a 12+ character password. Verify the stored password is a hash and the marketing checkbox starts unchecked.
3. In the test database only, inspect the `CustomerToken` hash and use a test-created raw token to POST the verification form. Confirm expiry and single-use behavior.
4. Check that marketing status is `none` when unchecked. If opting in, confirm the separate `marketing_confirm` token only after verifying the account, then unsubscribe using the one-time link.
5. Sign into a verified account before checkout and confirm its order appears on that account only. Submit a guest order and confirm it remains available through the existing WhatsApp/tracking workflow without an account link.
6. To exercise email delivery in tests, mock the provider transport (`app.services.customer_mail._send_smtp`, `_send_resend`, or `_send_brevo`) or mock `urllib.request.urlopen`. Automated tests must never use a live provider credential.
7. Only after sender verification, sign into Admin > Email Studio, select a category and verified customer context, preview the message, then explicitly enter an address you control and type `SEND TEST` for an isolated test. For an actual multi-recipient send, review the recipient selection and type the exact `SEND N` confirmation shown. Automated tests must mock provider delivery.

Use HTTPS in production and set `SESSION_COOKIE_SECURE=1`. Registration, login, verification, password reset and Google sign-in are rate-limited per IP/action; session cookies remain HTTP-only and SameSite Lax. Password reset/verification raw tokens are only included in the generated email and are stored in the database as SHA-256 hashes. The email outbox stores recipient, subject, event, status and failure summary, not token links or message bodies. Review privacy wording and any retention schedule with the business owner; this implementation is not a legal compliance certification.


## Email Studio: manual-only operation

The six Email Studio categories are order confirmation, cart reminder, thank-you, promotions/new arrivals, order status/fulfilment update, and custom customer service. Reusable templates and one-off drafts are stored separately. Variables are allowlisted by category and safely substituted; product cards, order summaries, prices, images, and links are reloaded from current database records. Preview does not send. Test sends require an explicitly entered owner-controlled address, display a test warning, and are limited to three per admin per hour. Bulk sends require an exact `SEND N` confirmation.

Marketing and cart reminders are manual-only. The scheduled workflow is paused, the compatibility CLI command is a no-op, and opening a page, changing a cart, saving a draft/template, or deploying never sends marketing email. The app does not start a scheduler in Gunicorn. No cron service or paid worker is needed for these manual features. Existing order/security transactional behavior continues separately.

Cart activity currently records signed-in, verified account snapshots. Guest carts remain browser-local and are not included in admin activity or email. The cart activity page shows current catalogue prices and stock, checkout activity, age, prior episode reminder status, and eligibility reasons. A cart reminder can be sent manually only after at least two hours without activity, while checkout is inactive, when products remain available, and when the account is verified and subscribed. Prices and stock are rechecked at send time. One provider-accepted reminder is recorded per cart episode. The current cart schema does not link a cleared cart to a completed order, so the admin view labels it cleared/resolved instead of claiming an order association.

To deploy Email Studio on Render, configure the Build Command above and deploy normally. The schema migration does not send email. Set `PUBLIC_BASE_URL=https://fitystore.top`, `MAIL_PROVIDER=brevo`, `BREVO_API_KEY`, `MAIL_FROM_ADDRESS`, `MAIL_FROM_NAME`, `MAIL_FROM_VERIFIED=1` after Brevo verifies the sender/domain, and `MAIL_REPLY_TO` only if it points to a monitored inbox. Store credentials in Render environment settings, never source files. After the deploy succeeds, sign into Admin, review previews, then test only to an address you control. Brevo sending uses HTTPS; no cron or additional Render service is required.

For authenticated delivery events, set `BREVO_WEBHOOK_TOKEN` and configure Brevo to POST to `https://fitystore.top/webhooks/brevo/email-events` with the same value in the `X-Fity-Brevo-Token` header. Provider acceptance (`sent`) is not confirmed inbox delivery; only authenticated webhook events can mark delivery or suppression states. There is no automatic retry worker. Local and automated tests must use a mocked provider and a test database; never use production credentials in tests.

Kenyan direct marketing requires an appropriate legal basis and opt-out. The app requires verified explicit marketing subscription and an unsubscribe link for promotional sends, but this is not legal-compliance certification. Review the privacy notice, retention, and provider/data-transfer arrangements before launch.

# Storefront Banners

Admins can manage page banners at `/admin/storefront-banners`: add image banners, edit headings and descriptions, configure up to two safe destination links, publish or disable them, reorder slides, and set each page's autoplay interval. Existing Home, Shop, and Upcoming hero content is seeded as editable banner records; other supported storefront pages can use managed banners without removing their existing page content. Pages fall back to their built-in hero when no managed banner is published and enabled.

Banners use a centered, Jumia-style content width by default. The per-page **Fill the page width** setting remains an explicit edge-to-edge override. On upgrade, the previous full-width defaults are changed to compact once; admins can re-enable full width for any page.

The web app initializes the banner schema automatically. To initialize it manually, run `python -m flask --app manage:app migrate-storefront-banners`. The command is repeatable and preserves existing banner records.

# Media Showcases

The admin dashboard includes **Media Showcases** at `/admin/media-showcases`. Admins can create drafts, publish/disable them, schedule start and expiration times (entered as UTC), use a live responsive preview, duplicate, delete, and change order within a placement. Each showcase can use carousel, banner, grid, featured, mixed, single-card, or split layout. Carousel density and card counts are configurable. Per-item media keeps its natural ratio by default, with optional contain/cover fit and custom frame ratios. Named colour presets and custom pickers configure the section, cards, text, borders and buttons; text contrast is checked before saving.

Supported explicit placements are registered in `app/services/media_showcases.py` and have template slots in the matching page:

- Homepage: after hero/trust and before Featured Picks; before Departments; before Mamba Collection; before Upcoming Merchandise; before the final help section.
- About: after the banner/before Our Story; before the final call to action.
- Shop: before the product browse controls; after the shopping information strip.
- Upcoming: after the page banner/before the product ideas; before the request section.

The Gunicorn web entry point `wsgi:app` initializes the Media Showcase, Upcoming Products, and Storefront Banner tables once when the web application starts. Storefront Banner setup also seeds the existing Home, Shop, and Upcoming hero content as editable records without rewriting other business data. The separate `manage:app` Flask CLI entry point never runs web-only initialization, so customer/email migration workflows remain isolated; the repeatable `migrate-storefront-banners` command is available when manual setup is needed. PostgreSQL workers serialize each setup with transaction-scoped advisory locks; SQLite uses immediate transactions. Setup creates only missing feature tables and their supporting indexes, validates their schemas, and preserves existing records. If setup fails, it logs a safe diagnostic, disables only that feature for the process, keeps public pages available, and retries on the next application startup. The admin pages report when their storage is unavailable. No Render Shell command or external workflow is required.

The media library lists local static assets, product/category images and (when configured) public Cloudinary assets. It shows filenames, known dimensions, sizes and references; missing local showcase files are flagged. Reusing an asset stores a reference and never copies or deletes the original. New JPEG, PNG, WebP, GIF, MP4, MOV, M4V and WebM uploads are limited to 3.5 MB; actual image contents and video container signatures are checked. Configured Cloudinary is used for uploads. On local SQLite development only, files use the existing static upload folder; hosted storage without Cloudinary rejects uploads instead of writing to an ephemeral disk. No media bytes are stored in the database. Direct media links are previewed in the admin browser and are not downloaded by the server. YouTube links use the privacy-enhanced embed host; Vimeo links use the official player host. Arbitrary embed HTML is not accepted. Links can target products, categories, pages and the Mamba collection. Remote URL availability is not verified server-side. The feature adds no paid provider or dependency.
