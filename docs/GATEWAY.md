# Accepting payments with Bilyon

For developers of shops and apps. The full reference, with a "try it" button for every call, is at `/api/docs` on your
Bilyon server. Amounts are whole numbers of **santim**: `125000` is Br 1,250.00.

## Take your first payment

1. In the dashboard open **Developers** and copy a **test** secret key (`bsk_test_…`). Keys belong on your server, never in
   a web page or an app.
2. Create a payment and send the customer to its `checkout_url`:

```bash
curl http://localhost:8000/v1/checkout/initialize \
  -H "Authorization: Bearer bsk_test_..." -H "Content-Type: application/json" \
  -d '{"amount": 125000, "currency": "ETB", "tx_ref": "order-1001", "title": "Two bags of coffee",
       "return_url": "https://shop.example/thanks"}'
```

```json
{"id": "2f0c...", "tx_ref": "order-1001", "status": "pending", "amount": 125000,
 "checkout_url": "http://localhost:8000/checkout/2f0c...", "deep_link": "bilyon://checkout/2f0c...", ...}
```

3. The customer picks Bilyon, telebirr, M-PESA or a card. Your account never handles a card number or a PIN.
4. **Before you deliver, ask your server's own question.** What the browser says proves nothing: anyone can open your
   thank-you page.

```bash
curl http://localhost:8000/v1/checkout/verify/order-1001 -H "Authorization: Bearer bsk_test_..."
```

Deliver when `status` is `succeeded` **and** `amount` and `currency` are what you asked for.

`tx_ref` is yours: use your order number. Creating a payment with a `tx_ref` you already used is refused, so a retry after a
timeout can't charge a customer twice: look the first one up with `verify`.

## Hear about it: webhooks

Add an address under **Developers, Webhooks** (https only). We POST JSON like this and expect a 2xx answer within 10
seconds:

```json
{"id": "b1f...", "type": "payment.succeeded", "livemode": false, "created_at": "2026-12-25T10:16:02+00:00",
 "data": {"id": "2f0c...", "tx_ref": "order-1001", "status": "succeeded", "amount": 125000, "currency": "ETB",
          "fee": 1875, "net": 123125, "method": "telebirr", "payer": "0911...67", "metadata": {}, ...}}
```

Every request is signed: `Bilyon-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">`. Check it before you
believe anything, over the **raw** body.

<!-- sample:node -->
```js
// Node.js
const crypto = require('crypto');

function bilyonEvent(rawBody, header, secret) {
  const p = Object.fromEntries(header.split(',').map(x => x.split('=')));
  const mac = crypto.createHmac('sha256', secret).update(`${p.t}.${rawBody}`).digest();
  const given = Buffer.from(p.v1 || '', 'hex');
  if (given.length !== mac.length || !crypto.timingSafeEqual(given, mac)) throw new Error('Not from Bilyon');
  if (Math.abs(Date.now() / 1000 - Number(p.t)) > 300) throw new Error('Too old');
  return JSON.parse(rawBody);
}
```

<!-- sample:python -->
```python
# Python
import hashlib, hmac, json, time

def bilyon_event(raw_body: bytes, header: str, secret: str) -> dict:
    p = dict(x.split("=", 1) for x in header.split(","))
    mac = hmac.new(secret.encode(), p["t"].encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, p.get("v1", "")):
        raise ValueError("Not from Bilyon")
    if abs(time.time() - int(p["t"])) > 300:
        raise ValueError("Too old")
    return json.loads(raw_body)
```

<!-- sample:php -->
```php
<?php // PHP
function bilyon_event(string $rawBody, string $header, string $secret): array {
    parse_str(str_replace(',', '&', $header), $p);
    $mac = hash_hmac('sha256', $p['t'] . '.' . $rawBody, $secret);
    if (!hash_equals($mac, $p['v1'] ?? '')) throw new Exception('Not from Bilyon');
    if (abs(time() - (int) $p['t']) > 300) throw new Exception('Too old');
    return json_decode($rawBody, true);
}
```

The same event can arrive twice (your answer got lost), so remember the `id`s you handled. If you don't answer, we try again
after 1, 5 and 30 minutes, then 2, 6, 12 and 24 hours. Every attempt, and a button to send it again, is in the dashboard.

| Event | When |
|---|---|
| `payment.succeeded`, `payment.failed`, `payment.cancelled`, `payment.expired` | A payment ended |
| `payment.authorized` | Money is set aside, waiting for you to charge it |
| `refund.succeeded`, `refund.failed` | A refund reached the customer, or came back to you |
| `share.received` | A partner sent you your part of a sale |
| `invoice.sent`, `invoice.paid`, `invoice.voided` | Invoices |
| `subscription.created`, `.renewed`, `.past_due`, `.canceled` | Subscriptions |
| `payout.created`, `payout.paid`, `payout.failed` | Your money on its way to your bank |
| `bulk_payout.completed` | Everybody on a list has been paid, or their money came back |
| `dispute.created`, `.updated`, `.closed` | A customer says something went wrong |

## Checkout inside your own page

Add your website under **Developers, Websites** first (only listed sites may show the checkout in a frame), then:

```html
<script src="https://YOUR-BILYON-SERVER/js/checkout.js"></script>
<script>
  Bilyon.pay(checkoutUrl, {
    onPaid: function (payment) { location.href = '/thanks?order=' + payment.tx_ref; },
    onClose: function () { /* they changed their mind */ }
  });
</script>
```

`onPaid` is for saying thank you. Delivering still waits for your webhook or `verify`.

## Charge later

For hotels, taxis, or anything whose price isn't final. `"capture": "manual"` only sets the customer's money aside (Bilyon
wallets only). Then, within 7 days:

```bash
curl -X POST .../v1/checkout/order-1001/capture -H "Authorization: Bearer bsk_..." -d '{"amount": 90000}'  # the rest goes back
curl -X POST .../v1/checkout/order-1001/cancel  -H "Authorization: Bearer bsk_..."                          # all of it goes back
```

What you never charge goes back to the customer by itself.

## Give money back

```bash
curl -X POST .../v1/refunds -H "Authorization: Bearer bsk_..." -H "Idempotency-Key: refund-1001-1" \
  -d '{"tx_ref": "order-1001", "amount": 50000, "reason": "One bag was missing"}'
```

The `Idempotency-Key` is any text of 8 to 100 characters that you make up for this one refund. If your request times out,
send it again with the same key: the refund happens once. Calls that send money out all need one.

Leave `amount` out for all of it. Money returns the way it came: to the Bilyon wallet, telebirr, M-PESA or card. If the
provider can't take it back you get `refund.failed` and the money is in your balance again.

## Share a sale with a partner

A marketplace and its sellers, a shop and its courier. Invite the partner by till number in the dashboard (they have to
accept), then either let them have a part of every sale, or say it per payment:

```json
{"amount": 150000, "currency": "ETB", "shares": [{"partner": "<id from GET /v1/partners>", "percent": 12}]}
```

Partners get their part in the same instant. Refunds take the same share back.

## Pay many people

Salaries, suppliers, prize money: `POST /v1/bulk-payouts` with up to 500 people, each with a `phone_number` (their Bilyon
wallet) or a `bank` and `account_number`. An API key can only **prepare** a list. The owner sees every name next to the name
the bank has, and approves it on their own phone, so a stolen key can't send money to anyone.

## Ways to be paid without writing code

Payment links, invoices, subscriptions, a printed counter code (it works with Ethiopia's national QR standard), typing the
till number, sending a request to the customer's phone, and touching phones. All of them show up in the same list and send
the same webhooks.

## Test mode

Test keys, test payments and test webhooks live apart from real ones and never touch real money. telebirr and cards show a
stand-in page where you choose what happens. For M-PESA the last digit of the phone number decides: `2` has no money, `3`
cancels, anything else pays after a few seconds. A refund ending in 13 santim is refused, so you can practise that too.

## When something is refused

Every error looks the same. Show `message` to people, and act on `code`:

```json
{"error": {"code": "PAYMENT_NOT_PENDING", "message": "This payment is no longer open", "detail": {}}}
```

`429` means slow down (see the `Retry-After` header). `5xx` means we don't know: look the payment up before you try again.
