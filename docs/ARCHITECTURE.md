# How Bilyon is built

One Django server, one PostgreSQL database, one React Native app, and web pages for shops, staff and people without an account.
This page explains the shape of it and the few rules everything follows. The other documents go deeper: [touch to pay](TOUCH.md),
[security](SECURITY.md), [the API for shops](GATEWAY.md), [going live](DEPLOY.md). Every endpoint is described at `/api/docs`.

```
  phone app (React Native)            shops' own servers          browsers
  keys in the security chip           API keys, webhooks          checkout, links, invoices, dashboard, staff console
          |  signed requests, socket          |                          |
          +-------------------+---------------+--------------------------+
                              |
                 Django: REST API, web pages, sockets (ASGI)          sweeper, webhook sender (same code)
                              |                                              |
              PostgreSQL: ledger and everything else        Redis (or PostgreSQL): sockets, rate limits, one-time tickets
                              |
      telebirr, M-PESA, cards, banks, bills, SMS, national ID  (each behind a connector; a sandbox stands in)
```

## The rules

1. **Amounts are whole numbers of santim.** Never floating point, on either side.
2. **Money only moves through `ledger.post_entry`.** An entry has two or more legs that add up to zero in each currency. The
   database checks that again when the transaction commits, and refuses to change or delete a leg.
3. **A balance can't go below zero** (a database constraint), except the few accounts that stand for the outside world.
4. **Lock first, then look.** Accounts are locked in a fixed order and read again under the lock.
5. **Everything that moves money has an idempotency key**: once in `idempotency_records` (same question, same answer) and once as a
   unique key on the entry (two at the same instant: one wins, the other gets its answer).
6. **Money leaves in two steps.** First it is booked and committed; only then is a bank or provider told, under a reference that
   makes telling them twice harmless. Until they confirm, it waits in an account of its own.
7. **Somebody outside saying "paid" is a hint.** We ask the provider ourselves and compare the exact amount.
8. **Limits count in birr**, whatever the currency.

`python manage.py bilyon_reconcile` proves 2, 3 and 6 on the whole database: entries balance, balances equal their history, and every
hold and transfer in flight matches the account it waits in.

## Accounts in the ledger

| Belongs to | Accounts |
|---|---|
| A person | Wallet (one per currency), offline money on their phone |
| A business | Its balance |
| An agent | Float |
| Waiting | Payments to charge later, transfers on their way to banks, cash-out codes, disputes, money sent by link, bills not yet confirmed |
| Bilyon | Fees, exchange, corrections, commissions, and the outside world (what came in and went out through providers) |

## The server, app by app (`backend/apps`)

| App | What it does |
|---|---|
| `accounts` | Phone number, SMS code and PIN; trusted phones; signed requests; fingerprint and passkeys; authenticator codes; signing in on the web with a QR code |
| `ledger` | Entries, balances, history, reconciliation |
| `risk`, `compliance` | Limits, fraud rules, ID and business checks, the staff console, audit log, corrections by two people |
| `merchants` | Businesses, payments, checkout, holds, refunds, partners, API keys, webhooks, the counter code |
| `methods` | telebirr, M-PESA and cards: paying a checkout, and filling a wallet |
| `settlements` | Banks: payouts, lists of people to pay, sending from a wallet |
| `billing`, `disputes`, `bills` | Links, invoices, subscriptions; complaints; electricity, water, airtime |
| `offline` | Touch-to-pay money: loading, name cards, settling |
| `guestpay` | Paying on somebody else's phone |
| `agents`, `requests`, `split`, `links`, `gestures`, `fx`, `social`, `miniapps` | Cash in and out, asking for money, splitting bills, money by link, flicking money, currencies, names, mini-apps |
| `events`, `notifications` | Live updates over one socket, the inbox, SMS receipts, PDF statements |
| `dashboard` | The website for shops |
| `core` | Errors, idempotency, confirmations, encryption, rate limits, safe outgoing requests, the start page |

## Signing in

1. Phone number, then a code by SMS. The answer doesn't say whether the number has an account.
2. The app makes a key in the phone's security chip and proves it holds it, together with the PIN (or a new account's PIN).
3. The server answers with a session that only works together with that key: each request carries a signature over the method,
   address, body and time (`apps/accounts/deviceproof.py`, `mobile/src/auth`).

Next time it is fingerprint, face or PIN alone, like telebirr. **Confirming a payment** goes through `apps/core/stepup.py`: the server
describes the exact action, the phone signs or the person types the PIN for that action, and the permission works once.

## A sale, from start to end

`merchants.initialize` makes a payment. However it is paid (wallet, touch, till number, a request on the phone, a borrowed phone,
telebirr, M-PESA, card), it ends in `_book_sale`: one entry that takes the money, the fee, and partners' shares at once. The same
transaction records the webhook, so an event exists exactly when the sale does.

telebirr, M-PESA and cards go through a `PaymentAttempt`. It is checked when the customer comes back, when the provider calls,
while the page is open, and by the sweeper, so a closed browser loses nothing. Money that can't be kept (paid twice, wrong
amount) goes back, and staff see the rare case where it can't.

## The app (`mobile/src`)

| Folder | What's in it |
|---|---|
| `screens` | What people see, grouped by task |
| `ui` | The look: type, colours, the woven pattern, icons, keypad |
| `auth`, `api` | Signing in, signed requests, the typed client, the event socket |
| `touch`, `offline` | Touch to pay: the conversation, radios, vault, settling |
| `gestures`, `split`, `guest`, `miniapp` | Flicking, shaking, borrowed phones, shops inside the app |
| `lib` | Money, dates, encodings, cryptography, reading QR codes |
| `simulator`, `../web` | Stand-ins for the chip and radios, for the browser version and tests |

Hardware is behind interfaces (`src/native/types.ts`), so the browser version runs the same code with stand-ins. The native half is
in `mobile/modules/bilyon-native` (Kotlin and Swift). Animations answer something you did, and are off when the phone asks for less motion.

## The look

White cotton, hill green, Meskel yellow. Green is where money rests, yellow is the one thing to press and, filling the whole screen,
*you've been paid*. The woven band is the hem of a habesha kemis; its pattern is made from who or what it belongs to, and in touch to
pay it is a real check: both phones draw the same one or something is wrong. Type is Bilyon Sans, with Noto Sans Ethiopic for Amharic.

## What runs in the background

| Command | Does |
|---|---|
| `bilyon_sweep --loop` (or a timer on `/cron/housekeeping`, or the server itself: `apps/core/housekeeping.py`) | Asks providers about open payments, refunds, payouts, transfers and bills; lets go of holds; renews subscriptions; closes what ran out |
| `bilyon_webhooks --loop` | Sends webhooks, tries again for a day |
| `bilyon_reconcile` | Checks the whole ledger, and fails if anything is off |

With `start.bat` the server does the first two itself.
