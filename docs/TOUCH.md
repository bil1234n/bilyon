# Touch to pay, without internet

Two phones touch, and money moves, with no signal on either. This page explains how it works, what stops cheating, and what
is left over that you should know about.

## What people do

* The person being paid taps **Touch**, **Get paid**, and types an amount (or leaves it open).
* The payer taps **Touch**, **Pay**, confirms with fingerprint, face or PIN, and holds the phones together.
* Both phones draw the same woven pattern across the gap, the payer's phone shows the **name and amount**, and the other
  phone turns yellow: *You got Br 120.00 from Liya Mekonnen*.
* When either phone is online again the payment settles by itself.

Offline money is loaded beforehand, from the wallet, while there is internet: up to 2,000 birr at a time, 3,000 in total, and
1,000 per touch. What isn't used returns after three days. All of these are settings.

## Why not a hotspot or AirDrop?

An app isn't allowed to start AirDrop or Quick Share, both need several taps and minutes of pairing, and both work across a
room, so "the phone I touched" and "the phone I paid" could be different ones. Touch uses radios that apps may use and that
can tell what is close:

| Phones | How they talk | Why it counts as touching |
|---|---|---|
| Android and Android | NFC (the payer's phone reads the other one) | NFC reaches about 4 cm |
| iPhone involved | Bluetooth LE | The signal must stay as strong as when phones touch (at most 46 dB lost, three times in a row) and the motion sensors must feel the bump |
| No NFC, no Bluetooth, or a broken radio | Two QR codes, one on each screen | You point the camera at that phone |

An iPhone app may only act as an NFC card in the countries on
[Apple's list](https://developer.apple.com/support/nfc-se-platform). In December 2026 Egypt, South Africa and the Emirates
were on it and Ethiopia wasn't, which is why iPhones use Bluetooth here. The app is ready to change over if that changes.

## The conversation

```
payer                                                     the one being paid
1 HELLO    a throwaway key, a random number          ->
                                                     <-   2 OFFER    a throwaway key, and encrypted:
                                                                     identity card, request, signature
   check the card, the signature, the block list
   show name and amount; the owner has confirmed
3 PAY      encrypted: allowance, signed token, card  ->
                                                                     check both signatures, amount, block list; store it
                                                     <-   4 RECEIPT  encrypted, signed by the phone that got the money
```

* **Identity card**: the person's name and the key in their phone's security chip, signed by our server, valid 14 days. A phone
  that makes up a name has no such card.
* **Allowance**: "this phone may spend up to this much, until then", signed by our server when the money was loaded. The money
  has already left the wallet at that point, so it can't be spent twice there and here.
* **Token**: one payment, signed inside the payer's security chip, which refuses unless the owner just confirmed. It carries a
  counter that only goes up and a random number.
* **Encryption**: a fresh P-256 key on each side for every touch, HKDF-SHA256 to two keys, ChaCha20-Poly1305. The signature in
  step 2 covers *this* conversation, so an answer recorded yesterday or relayed from another phone doesn't fit. The pattern
  on both screens comes from the same secret: if they differ, somebody is in between.

Exact formats, for anyone writing another client: messages are CBOR maps `{t: 1|2|3|4|9, ...}`. The transcript hash is
SHA-256 over HELLO and the second key. The offer signature covers `bilyon-touch-offer-v1 ‖ hash ‖ SHA-256(request)`; the receipt
signature covers `bilyon-touch-receipt-v1 ‖ session ‖ token hash ‖ time`. Over NFC the app id is `F042494C594F4E31` and answers
that don't fit in one APDU are fetched in parts; over Bluetooth the service is `42494c59-4f4e-4001-8000-746f75636821`.
Allowances, tokens and cards are COSE_Sign1 with ES256. `mobile/__tests__/fixtures/cose_vectors.json` has test vectors that the
server and the app both check.

## When the phones part too early

| Where it broke | What happens |
|---|---|
| Before step 3 | Nothing was sent. |
| After 3, before 4 | The payer's phone shows **unconfirmed**. Touching the *same* phone again sends the *same* token, which can only count once. It refuses to touch anybody else with that money until it is settled. |
| After 4 | Both phones have proof. Either of them can settle it. |

## How it settles

`POST /v1/offline/sync` from either phone. The server checks both signatures again and moves the money exactly once:

| What it sees | What it does |
|---|---|
| The same token again | Fine, already done |
| The same counter with a different payment | Refused, written to the audit log, the phone's offline money is frozen |
| A random number used before, or more than the allowance | The same |
| The person being paid had already handed over goods | They are paid as long as the allowance covers it: the first valid payment wins |

Staff see every refused payment under **Risk cases**.

## What it stops, and how

| Attack | Why it fails |
|---|---|
| Paying from a phone in someone's pocket | The payer's phone always speaks first and never answers a touch. Without the owner's confirmation the chip doesn't sign. |
| Relaying the touch to a till far away (malware such as NGate, SuperCard X and Ghost Tap does this to cards) | The answer must come within 1.5 s over NFC and is signed for this one conversation; the payer sees the real name of whoever would get the money; amounts are small. |
| Copying the app's data to another phone | The keys are in the security chip and never leave it. |
| Rolling back the phone (restoring an old backup) to spend twice | The counter lives in the chip-protected vault and isn't in backups. If somebody beats that, the server refuses the second payment and freezes the phone. The loss is limited to what was loaded. |
| A made-up amount or name | Both are inside what the other phone signs. |
| A stolen phone | Offline money still needs a fingerprint, face or PIN: always above 500 birr, after 5 payments, or after 1,000 birr since the last PIN. |
| A rooted phone | Offline money is switched off on it. |

**What is left:** a person who breaks their own phone's security chip could pay two people with the same money before either is
online. No offline system can rule that out. That is why loads are small, short-lived, tied to a checked person, and why the
second payment freezes the account.

## Rules on the payer's phone

Up to 300 birr to someone with a checked identity or whom you paid before: fingerprint or face, once, and it's done. Above
that: name and amount first, then confirm. Above 500 birr, or after five payments or 1,000 birr since the last time: the PIN.
A phone without fingerprint or face always asks for the PIN.

## Across the table: throwing it (needs internet)

For somebody you can see but not reach. Say who and how much, confirm once, and their phone lights up: "Liya is throwing you
Br 50". They tap **Catch it**, you flick your phone towards them or push the coin off the top of your screen, and it lands on
theirs. It works on every phone: you aim by choosing the person, not with a distance chip.

* **Only the person you named can catch it.** Their phone is told after you have confirmed, and "Not now" ends it.
* **The confirmation is for this throw only**, to this person, for this amount, for two minutes, and works once.
* **The money moves when it lands**, in one step, exactly once. If either phone drops off the network, or nobody catches it in
  15 seconds, nothing has moved. Both phones pick up where they were when the line comes back.
* **What's in your wallet stays yours.** If a throw is refused because of your balance, your limits or a fraud rule, you see why.
  They only see that it was stopped, and staff see the fraud case.

The rooms are in `backend/apps/gestures`, the screens in `mobile/src/screens/flick`.

## Where the code is

`mobile/src/touch` (the conversation, limits, both radios), `mobile/src/offline` (vault, checks, settling),
`mobile/modules/bilyon-native` (Kotlin and Swift: NFC, Bluetooth, chip keys), `backend/apps/offline` (loading, identity cards,
settling). `mobile/__tests__/touch.test.ts` plays the attacks above against it.
