# Security

**No payment system is impossible to attack, and anyone who promises that is wrong.** What good ones do is make each attack
hard, keep the loss small when one works, notice quickly, and recover. This page says how Bilyon does each of those, which
tests prove it, and what is still open. Before real money goes through it, have an independent team attack it.

## The idea

* A password, a code or a stolen session is never enough. The phone's security chip signs every request with a key that can't
  leave it, and money only moves after the owner confirms that exact payment.
* The server believes nothing it is told. Prices, limits, names, who owns what and whether somebody paid are always looked up.
* Every birr is in a double-entry ledger that the database itself refuses to unbalance or edit.

## Attacks and answers

### Taking over somebody's account

| Attack | What stops it | Tests |
|---|---|---|
| Stealing a session (malware, a proxy, a leaked log) | Requests from the app are signed by the phone's chip (`Bilyon-Proof`: method, address, body, time). A token without the phone is useless. Sockets use one-time tickets. | `test_phone_auth`, `signedRequests` |
| Guessing the PIN | 5 tries, then a wait that doubles up to a day. Easy PINs are refused. | `test_phone_auth` |
| Stealing the database | PINs are Argon2id with a pepper that isn't in the database. ID photos, authenticator secrets and webhook secrets are encrypted (AES-256-GCM) with a key that isn't either. | `test_security` |
| **SIM swap**: taking over the phone number | A new phone needs the SMS code **and** the PIN. Resetting the PIN by SMS signs out every phone, tells the old one, and for a day allows only small payments, no cash and no bank transfers. | `test_phone_auth`, `test_security` |
| Talking somebody into reading out a code | The SMS says what it is for and to tell nobody. Codes last 5 minutes, work once, and alone don't open an account. | |
| Finding out who uses Bilyon | Sign-in, "send it to my phone" and invites answer the same whether or not the number has an account. Looking people up is limited per hour and per day. | `test_phone_auth`, `test_send_to_phone` |
| Using a lost phone | Fingerprint, face or PIN to open and to pay. Sign in on another phone (SMS code and PIN) to remove the lost one or freeze everything; support can freeze an account too. | `test_security` |
| After a SIM swap: the thief has your number and a new PIN | The old phone still proves who you are: it shows what happened and freezes the account with one tap, even though it was signed out. Only that phone, or support, can undo it. | `test_phone_auth` |

### Moving money that isn't yours

| Attack | What stops it | Tests |
|---|---|---|
| Changing the amount or the receiver on the way | Confirming signs *this* amount to *this* person. The confirmation works for one request, once. | `test_security` |
| Repeating a payment | Every payment has an idempotency key, checked twice: in a table and by a unique constraint in the ledger. | `test_ledger` |
| Spending the same balance in two requests at once | Rows are locked in a fixed order; balances can't go below zero in the database. | `test_ledger` |
| Large thefts | Above 500 birr every payment is confirmed; above 10,000 with fingerprint or face **and** PIN. Limits per payment and per day grow with checked ID. Speed and first-payment rules stop or flag the rest. | `test_compliance` |
| Pulling money out of a phone by touch | See [TOUCH.md](TOUCH.md). | `touch.test.ts` |
| A dishonest shop reading a customer's PIN on the shop's phone | Off unless the customer turned it on, a separate PIN with its own small limits, encrypted for the server before it leaves the screen, only at checked businesses, and the owner gets a message at once. | `test_guest_pay` |

### Attacking a business

| Attack | What stops it | Tests |
|---|---|---|
| A stolen API key | It can take payments, refund them to whoever paid, and pay out to the business's own bank account. It can't add a bank account, make keys or send money to anyone else: lists of people to pay are approved on the owner's phone. Keys are stored as hashes, and every call is in the request log. | `test_merchants`, `test_bulk_payouts` |
| Pretending a payment happened | "Paid" only ever comes from the ledger. For telebirr and cards a callback is just a hint, and we ask them ourselves. M-PESA can't be asked, so its callback needs a secret address and must match the request. The amount must be exact. | `test_ways_to_pay` |
| Fake webhooks to the shop | Signed with a secret per address, with a time in it. | `test_merchants` |
| Using webhooks to reach our own network | Only https to public addresses. The address we checked is the address we connect to, so changing DNS in between doesn't help. | `test_security` |
| Changing the payout account | Only the owner can, it can't be used for a day, and the owner is told by SMS. | `test_payouts` |
| Hiding the checkout in a hostile page | Only the shop's own listed websites may show it in a frame. Scripts are limited to ours (no inline script runs). | `test_merchants`, `test_security` |

### From the inside

Staff sign in with an authenticator app. Everything they change lands in an audit log that the database won't let anyone edit.
Correcting a balance needs two people. Django's own admin is off, because it would go around all of that.

## Changing secrets

Do this once a year, when somebody with access leaves, and at once if one may have leaked. `python manage.py bilyon_genkeys` prints
new ones.

| Secret | How to change it | What people notice |
|---|---|---|
| `DJANGO_SECRET_KEY` | Replace it | Shops and staff sign in to the website again |
| `BILYON_SESSION_SECRET` | Move the old value to `BILYON_SESSION_SECRET_PREVIOUS`, set the new one. Clear the old one after 12 hours. After a leak: don't keep the old one | Nothing (after a leak: everybody signs in again) |
| `BILYON_DATA_KEY` | Move the old value to `BILYON_DATA_KEY_PREVIOUS`, set the new one. New data uses the new key; keep the old one as long as old documents exist | Nothing |
| `BILYON_PIN_PEPPER` | Raise `BILYON_PIN_PEPPER_ID`, put the old one in `BILYON_PIN_PEPPER_PREVIOUS_JSON` as `{"1": "old"}`, set the new one. Each PIN moves over the next time it is used | Nothing |
| `BILYON_SERVER_SIGNING_KEY_PEM` (offline money) | 1. Put the **new** key in `BILYON_SERVER_SIGNING_KEYS_OTHER_PEM` and wait 14 days, so every phone that can be paid offline has heard of it. 2. Swap the two. 3. After another 14 days remove the old one | Nothing |
| The same, after a leak | Set the new key, and put the old one in `BILYON_SERVER_SIGNING_KEYS_LEAKED_PEM`. Phones stop trusting it the next time they are online; money already on phones still settles, because the server compares it with its own records | Some touch payments wait until both phones have been online |
| Provider keys (telebirr, M-PESA, cards, bank, SMS) | Get a new one from them, replace, restart | Nothing |

## Pinning your certificate in the app

Even a certificate authority that is tricked into making a certificate for your domain can't read the app's traffic when the app
only accepts keys you listed. Always list **two**: the one in use and a spare that isn't on any server.

```bash
# the key your server uses now
openssl s_client -connect pay.example.et:443 -servername pay.example.et </dev/null 2>/dev/null \
  | openssl x509 -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64

# a spare: keep this file offline and use it for the certificate after next
openssl ecparam -name prime256v1 -genkey -noout -out spare.key
openssl pkey -in spare.key -pubout -outform der | openssl dgst -sha256 -binary | base64
```

Android: build with `BILYON_API_HOST=pay.example.et` and `BILYON_TLS_PINS=<first>,<second>`. iPhone: add the same two under
`NSAppTransportSecurity`, `NSPinnedDomains` in `Info.plist`. If you get certificates from Let's Encrypt, tell it to keep the key
(`certbot renew --reuse-key`), or the app stops working at the next renewal.

## What is still open

* **Nobody independent has tested it yet.** That is the most important line on this page.
* The NFC, Bluetooth and security-chip code has been compiled and partly run on a computer, not yet on phones.
* The connections to telebirr, M-PESA, cards, banks, bills, SMS and Fayda were built from their documentation and tested against
  stand-ins, not against the real services.
* The offline double-spend that is left is described at the end of [TOUCH.md](TOUCH.md).
* A phone whose operating system is taken over can show its owner anything. Rooted phones lose offline money and are marked for
  the risk rules, but no app can fully detect this.
* There is no push notification service yet (it needs your own Firebase and Apple accounts); people see messages in the app and
  by SMS.
* Denial of service: rate limits protect the application, but a large flood has to be stopped in front of it, by your hosting
  provider or a service such as Cloudflare.

## Reporting a problem

Publish an address such as `security@your-domain` and a `/.well-known/security.txt` before launch, answer within two days, and
don't threaten people who report honestly.
