# The online test system: Vercel and Neon

**https://bilyon.vercel.app** runs the newest version of this repository. Everything works the way it will for real, but the money is
pretend and the banks, telebirr, M-PESA, cards and bills are stand-ins. Every page says so.

| | |
|---|---|
| Server and web pages | Vercel, project `bilyon`, Frankfurt |
| Database | Neon, project `bilyon`, Frankfurt |
| Code | this repository, folder `backend` |
| Android app | [bilyon-test.apk](https://github.com/bil1234n/bilyon/releases/download/test-app/bilyon-test.apk), built by GitHub |

Nothing else is needed. Rate limits, one-time tickets and live messages between server copies are kept in the database
(`BILYON_SHARED_STATE=postgres`). If you add a Redis later, Bilyon uses it as soon as `REDIS_URL` is set.

## Getting in

No SMS is sent from a test system. Instead of an SMS code everybody types the **test code**, and the demo people have a **PIN**. Both
are in Vercel under *Settings, Environment Variables*: `BILYON_TEST_CODE` and `BILYON_DEMO_PIN`. Give them only to people who may
test: without the test code nobody can open an account or get into one.

Liya 0911 000 101 and Abel 0911 000 102 are customers, Kaleb 0911 000 000 owns the demo shop (`/dashboard/`), Sara 0911 000 109 works at
Bilyon (`/ops/`). The PIN 482915 in the README is for your own computer only and doesn't work here.

To change the test code: edit it in Vercel, then *Deployments, Redeploy*. People who are signed in already stay signed in.

## Changing something

```bash
git add -A
git commit -m "What changed"
git push
```

Vercel builds the new version, brings the database up to date (`python manage.py bilyon_release`, which runs the migrations), and only
then sends visitors to it. If anything fails, the old version stays online. GitHub runs all tests at the same time, and builds a
new Android app when something in `mobile/` changed.

Migrations by hand, from your own computer, in a new PowerShell window (the address is in the Neon console: *Connect*, connection
pooling off; `uv` is there once `start.bat` has run). Close the window afterwards, so nothing else uses the online database:

```powershell
cd backend
$env:DATABASE_URL = "postgresql://...neon.tech/bilyon?sslmode=require"
uv run manage.py migrate
```

A new migration for a change in the models: `uv run manage.py makemigrations`. Commit the file it makes.

Going back: Vercel, *Deployments*, the older one, *Instant Rollback*. Neon keeps the last hours of the database: *Restore*.

## When something is wrong

* **The build failed:** Vercel, *Deployments*, the red one. The last lines say why. "Missing required environment variables" names them.
* **A page says "Server Error":** Vercel, *Logs*. Every answer carries an `X-Request-ID`, and the log lines have the same one.
* **Is it up?** `/healthz` (the server) and `/readyz` (and the database).

## What the free plans mean

* **Vercel Hobby** is for personal, non-commercial use. A business needs Pro. On Hobby the timer runs once a day, so Bilyon also
  does its housekeeping after answering somebody (`BILYON_HOUSEKEEPING=traffic`). Nobody there, nothing to do. On Pro, change the
  schedule in `backend/vercel.json` to `* * * * *`.
* **Live connections** (balance updates, throwing money) end after five minutes at the latest, because that is how long a function may
  run. The app connects again by itself and catches up.
* **Neon Free** sleeps after five quiet minutes. The first page after that takes a second longer.

## The same again, in another account

```bash
npm install -g vercel
cd backend
vercel login
vercel link                              # a new project, framework Django
vercel integration add neon              # a database; sets DATABASE_URL and DATABASE_URL_UNPOOLED
uv run manage.py bilyon_genkeys          # five secrets
```

Put into the project (*Settings, Environment Variables*, Production only, marked sensitive): the five secrets, `BILYON_TEST_CODE`,
`BILYON_DEMO_PIN` and `BILYON_DEMO_GUEST_PIN` (six digits each, your own), and `CRON_SECRET` (any long random text). Then:

```bash
vercel deploy --prod
```

The address, allowed hosts and passkey settings follow from the project by themselves.

## From here to real money

A test system can't be switched over: it refuses to start when something real is connected. Real customers need a system of their own
with `DJANGO_SETTINGS_MODULE=config.settings.production`, **new** secrets, an SMS gateway, the licence and the contracts. That list is
[DEPLOY.md](DEPLOY.md).
