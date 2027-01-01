# Putting Bilyon in front of real customers

`start.bat` is for trying things out, and [the online test system](VERCEL.md) for showing it to others. This page is the list for
real money. Do the parts in order.

## 1. Before any code: permission and partners

* **A licence.** Holding customers' money and running a payment gateway in Ethiopia needs a licence from the National Bank of
  Ethiopia (payment instrument issuer and/or payment system operator, directive ONPS/10/2025). Talk to a lawyer first; this
  page isn't legal advice.
* **Where the money is.** Customer balances must sit in a bank account that is separate from yours. The ledger's *Overview*
  tells you every day how much must be there.
* **Contracts and keys** for what you switch on: telebirr (Ethio telecom), M-PESA (Safaricom), a bank with a Mastercard Gateway for
  cards, a bank or EthSwitch for transfers out, a bill aggregator, an SMS gateway, and Fayda (National ID Program) for
  paying on somebody else's phone by face.
* **An independent security test** of this code and your servers, before launch and every year.

Anything you have no contract for stays off. Production never pretends: without real connections, bank transfers, bills,
telebirr, M-PESA, cards and currency exchange all say "not available yet" instead of taking money.

## 2. The server

You need PostgreSQL 15 or newer, Redis 7, and something that terminates TLS (a load balancer, nginx or Caddy). Without Redis, set
`BILYON_SHARED_STATE=postgres`: rate limits, one-time tickets and live messages then live in the database, which is fine until
there is a lot of traffic.

```bash
docker build -t bilyon backend            # exact dependency versions, checked by hash; runs without root
docker run --rm bilyon python manage.py bilyon_genkeys   # five secrets: put them in your secret manager
```

Settings are listed and explained in [.env.example](../.env.example). Production refuses to start until the ones that matter are
set and safe: secrets that are missing, short or equal, a public address without https, `*` as an allowed host, or a live
provider without credentials all stop it, with a message that says which.

Run three things from the same image:

| What | Command | How many |
|---|---|---|
| The API and web pages | the image's own command (uvicorn) | two or more |
| Housekeeping: renewals, holds, bank answers, money that goes back | `python manage.py bilyon_sweep --loop --interval 30` | one |
| Webhooks | `python manage.py bilyon_webhooks --loop --interval 1` | one or more |

Run `python manage.py bilyon_release` before each new version starts: it applies the migrations, one server at a time.

Each server process keeps up to 10 database connections (`DB_POOL_SIZE`), plus one for live messages when there is no Redis. With a
pooler in front of PostgreSQL (PgBouncer, Neon), give its address as `DATABASE_URL` and the direct one as `DATABASE_URL_UNPOOLED`.

In front of it:

* Forward `X-Forwarded-For` and `X-Forwarded-Proto`, and set `TRUSTED_PROXY_COUNT` to how many proxies add to them (usually 1).
* Let WebSockets through on `/v1/ws/`.
* Health checks: `/healthz` (the process is up) and `/readyz` (and the database answers). They work by IP and plain http.
* Only the load balancer may reach the containers, and only the containers may reach PostgreSQL and Redis.

Every request carries an `X-Request-ID`, and logs are JSON with the same id, so one customer's complaint can be followed all
the way through.

## 3. The first staff member

```bash
python manage.py shell -c "from apps.accounts.models import User; User.objects.filter(phone='+2519...').update(is_staff=True)"
```

They sign up in the app first. The console at `/ops/` then asks them to set up an authenticator app before it opens. Correcting a
balance by hand always needs a second staff member to approve it, so make two.

## 4. The apps

**Server address:** `mobile/app.json`, `server.production`, with https. It says the online test system now.

**Android:** make an upload key once and keep it safe, then build the bundle for Play:

```bash
keytool -genkeypair -v -keystore bilyon-upload.jks -alias bilyon -keyalg RSA -keysize 4096 -validity 10000
cd mobile && npm ci && cd android
BILYON_UPLOAD_STORE_FILE=/secure/bilyon-upload.jks BILYON_UPLOAD_STORE_PASSWORD=... BILYON_UPLOAD_KEY_ALIAS=bilyon \
BILYON_UPLOAD_KEY_PASSWORD=... BILYON_API_HOST=pay.example.et BILYON_TLS_PINS=...,... ./gradlew bundleRelease
```

**iPhone:** open `mobile/ios/Bilyon.xcworkspace` on a Mac after `pod install`, set your team, and archive.

Then set `BILYON_SMS_APP_HASH` (Android) and `BILYON_SMS_DOMAIN` (iPhone) so sign-in codes fill themselves in.

**Try these on real phones before launch**, because they can't be tested on a computer: touching two Androids, an Android and an
iPhone, a phone with NFC off, fingerprint and face, a phone without either, airplane mode, and pulling the phones apart in
the middle.

## 5. Every day

* **`/ops/ledger`** (or `python manage.py bilyon_reconcile`, which fails when something is off, so a monitor can run it): entries
  balance, balances match their history, and every hold and transfer on its way adds up. If a check ever fails, stop payouts first
  and ask questions second.
* Compare the *External funding* line with what telebirr, M-PESA and the bank say they sent you.
* **`/ops/outside`**: money that came in twice and couldn't be sent back automatically. **`/ops/cases`**: risk cases.
* **Back up** PostgreSQL continuously (point-in-time recovery), keep a copy in another place, and practise restoring it. The
  secrets are *not* in the database: back them up separately, or a restored database is unreadable.

## 6. If something goes wrong

1. Turn off the part that is affected: set its provider to `off` and restart, or freeze the accounts in `/ops/users`.
2. Change what may have leaked. [SECURITY.md](SECURITY.md) says how to change each secret without signing everybody out.
3. The audit log (`/ops/audit`), the ledger and the request ids tell you what happened. None of them can be edited.
4. Tell the National Bank, your partners and the affected customers. The law and your contracts say how fast.
