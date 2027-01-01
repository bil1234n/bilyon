# Bilyon

A wallet, a payment gateway for shops, and touch-to-pay that works with no internet, made for Ethiopia.

## Try it

**Windows:** double-click **`start.bat`**. **macOS, Linux:** run `./start.sh`.

The first time it downloads what it needs (about 150 MB, nothing is installed outside your user folder). Then your browser opens a
page with everything to try, and names to sign in with. The money is pretend, and it all stays on your computer.

| | |
|---|---|
| Two phones side by side | Touch them together and pay, also in airplane mode |
| A checkout page | What a customer sees: Bilyon, telebirr, M-PESA or card |
| The shop's dashboard | Sign in as Kaleb, 0911 000 000 |
| Bilyon's own console | Sign in as Sara, 0911 000 109 |
| API reference | Every endpoint, ready to try |

Customers are Liya (0911 000 101) and Abel (0911 000 102). On your own computer the PIN is 482915 for everybody.
`start.bat --fresh` starts over.

If Windows shows a blue warning the first time, choose **More info**, then **Run anyway**. An update is one file: put
`bilyon-update.zip` next to `start.bat` and start as usual. The version you had is kept in a folder called `_old_version`.

## Online

**https://bilyon.vercel.app** is the same thing on the internet: a test system on Vercel with a Neon database. The money is pretend
there too. To sign in you need a PIN and a test code from its owner. How it works, and how to change it:
[docs/VERCEL.md](docs/VERCEL.md).

## On real phones

Touching, fingerprint and Bluetooth need real phones.

* **Android, without installing anything on your computer:** open
  [bilyon-test.apk](https://github.com/bil1234n/bilyon/releases/download/test-app/bilyon-test.apk) on the phone. GitHub builds it after every
  change, and it talks to the online test system. For your own computer instead: **Actions, Android app, Run workflow**, and type the
  address that `start.bat` shows for phones.
* **Android Studio:** connect a phone by USB and run `start-android.bat` (talks to your computer), or `start-android.bat release` (the
  release version, talks to the online test system).

iPhone needs a Mac: `cd mobile && npm install && cd ios && pod install`, then open `Bilyon.xcworkspace`.

## What's inside

**For people:** sign in with phone number, SMS code and PIN, then just fingerprint, face or PIN. Send, request, split a bill, pay by QR
code or till number, throw it across the table, or send a link to somebody without an account. Add money from telebirr, M-PESA or a
card; send it to any bank account; cash in and out at agents. Bills and airtime, statements, disputes. Touch to pay without
internet. Pay on a shop's phone when yours is dead, with your face and a separate PIN.

**For shops:** checkout pages in English and Amharic, in your own website or by link; one integration for Bilyon, telebirr, M-PESA and
cards. Refunds, charging later, sharing sales with partners, invoices, subscriptions, a counter code that follows the national QR
standard. Paying salaries from a list, bank payouts, a team with roles, signed webhooks, test mode.

**For running it:** a staff console for ID checks, risk, disputes, bills and corrections; a double-entry ledger that proves itself; an
audit log nobody can edit.

## Read more

| | |
|---|---|
| [docs/GATEWAY.md](docs/GATEWAY.md) | Accept payments in your shop or app |
| [docs/TOUCH.md](docs/TOUCH.md) | How paying without internet works, and what stops cheating |
| [docs/SECURITY.md](docs/SECURITY.md) | Attacks and answers, changing secrets, what is still open |
| [docs/VERCEL.md](docs/VERCEL.md) | The online test system: Vercel and Neon |
| [docs/DEPLOY.md](docs/DEPLOY.md) | From here to real customers: licence, servers, stores |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How it's built |
| [.env.example](.env.example) | Every setting, explained |

**Before real money:** you need a licence from the National Bank of Ethiopia, contracts with the providers you switch on, and an
independent security test. Until then production mode refuses to pretend: whatever isn't connected says so.

## Working on it

The server needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 and every package in the exact version from `uv.lock`) and
Docker (for PostgreSQL and Redis):

```bash
cp .env.example .env && cp .env.example backend/.env
docker compose up -d db redis
cd backend
uv run manage.py migrate
uv run manage.py bilyon_demo
uv run manage.py runserver
uv run pytest
```

The app needs Node 20 or newer:

```bash
cd mobile && npm install
npm run typecheck && npm test
npm run web                                          # the browser version, into backend/webapp
BILYON_E2E_URL=http://127.0.0.1:8000 npm run test:e2e   # the app's code against a running server
```

`.github/workflows/ci.yml` runs all of it on every push.

```
backend/    Django server, web pages, tests      start.py is what start.bat runs
mobile/     React Native app                     modules/bilyon-native: Kotlin and Swift
docs/       the documents above
```
