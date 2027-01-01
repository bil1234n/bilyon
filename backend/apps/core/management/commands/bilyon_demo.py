"""Fill a development database with a realistic demo business, so the dashboard and app have something to show.

    python manage.py bilyon_demo            # owner +251911000000 / PIN 482915
    python manage.py bilyon_demo --pin 730264 --guest-pin 618350

Creates customers, a week of sales (live and test), refunds, payment links, invoices, a subscription plan with
subscribers, API keys and a webhook endpoint, two customer disputes and two teammates (Liya, admin, 0911000101;
Abel, support, 0911000102; same PIN). Liya is also an agent with 20,000 ETB float, and Abel can pay on other people's
phones (guest PIN 705316). Plus payments by telebirr, M-PESA and card, one waiting to be charged, a courier that gets a
share, and a list of salaries for the owner to approve. Sara (0911000109) and Yohannes (0911000108) work at
Bilyon: /ops/ has an ID, a trade licence and an unusual payment for them to look at. Safe to re-run; refuses to run with
production settings.
"""

from __future__ import annotations

import base64
import random
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.phone import set_pin, validate_new_pin
from apps.billing import services as billing
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.merchants import services as merchants
from apps.merchants.models import Merchant, Payment, WebhookEndpoint

CUSTOMERS = [
    ("Abebe Kebede", "abebe"),
    ("Meron Tesfaye", "meron"),
    ("Dawit Haile", "dawit"),
    ("Hanna Girma", "hanna"),
    ("Yonas Alemu", "yonas"),
    ("Selam Bekele", "selam"),
    ("Tigist Mekonnen", "tigist"),
    ("Samuel Tadesse", "samuel"),
]
ITEMS = [
    ("Macchiato", 6_500),
    ("Buna & cake", 12_000),
    ("Breakfast set", 28_000),
    ("Beans 500 g", 45_000),
    ("Catering deposit", 250_000),
    ("Croissant x4", 18_000),
    ("Gift card", 100_000),
]


class Command(BaseCommand):
    help = "Create a demo merchant with a week of realistic data (never where money is real)."
    pin, guest_pin = "482915", "705316"  # fine on your own computer, where only you can try them

    def add_arguments(self, parser):  # type: ignore[no-untyped-def]
        parser.add_argument("--pin", default="", help="everybody's PIN, instead of 482915")
        parser.add_argument("--guest-pin", default="", help="Abel's PIN for other people's phones, instead of 705316")

    @staticmethod
    def _bills(m: Merchant) -> None:
        billing.create_link(m, title="Coffee ceremony for 2", currency="ETB", amount=60_000)
        billing.create_link(m, title="Tip the baristas", currency="ETB", min_amount=1_000)
        due = timezone.localdate() + timedelta(days=10)
        billing.create_invoice(
            m,
            customer_name="Hilton Addis",
            customer_phone="+251911223344",
            currency="ETB",
            items=[
                {"description": "Pastry catering", "quantity": 120, "unit_amount": 3_500},
                {"description": "Delivery", "quantity": 1, "unit_amount": 50_000},
            ],
            due_date=due,
            tax_bps=1500,
            send=True,
        )
        billing.create_invoice(
            m,
            customer_name="Ethio Startups Hub",
            currency="ETB",
            items=[{"description": "Monthly coffee supply", "quantity": 1, "unit_amount": 420_000}],
            due_date=due,
            tax_bps=1500,
        )

    def _gateway(self, m: Merchant, owner: User) -> None:
        """Other ways to pay, charging later, partners, paying people."""
        from apps.guestpay import services as guest
        from apps.merchants import partners
        from apps.methods import services as methods
        from apps.methods import topups
        from apps.settlements import bulk, transfers

        liya, abel = User.objects.get(handle="liya"), User.objects.get(handle="abel")
        selam, new = User.objects.get_or_create(handle="selamg", defaults={
            "display_name": "Selam Girma", "phone": "+251911000103", "kyc_level": 1, "always_confirm": True})
        if new:
            set_pin(selam, self.pin)
            selam.save()
        if not guest.settings_out(abel)["enabled"]:
            most = guest.settings_out(abel)
            guest.turn_on(abel, self.guest_pin, most["max_per_payment"], most["max_per_day"], None)
        if m.partners.exists():
            return
        for title, amount, method, phone in [("Beans 500 g", 45_000, "telebirr", ""), ("Gift card", 100_000, "card", ""),
                                             ("Breakfast set", 28_000, "mpesa", "0711223344")]:
            p = merchants.initialize(m, amount=amount, currency="ETB", title=title)
            a = methods.start(p.id, method, phone)
            methods.choose_sandbox_outcome(a.id, "pay")
        with transaction.atomic():
            ledger.transfer(source=ledger.system(AccountKind.FUNDING, "ETB"), destination=ledger.wallet(liya.id, "ETB"),
                            amount=400_000, kind="DEPOSIT", idempotency_key="demo-gateway-liya")
            hall = merchants.initialize(m, amount=250_000, currency="ETB", title="Deposit for the upstairs room",
                                        capture_method="manual")
            merchants.confirm(liya, hall.id, "demo-hold-1")
        for who, amount, method in [(liya, 200_000, "telebirr"), (abel, 100_000, "telebirr")]:
            methods.choose_sandbox_outcome(topups.start(who, method, amount, "", f"demo-topup-{who.handle}").id, "pay")
        for i, (bank, account, amount, note) in enumerate([("cbe", "1000123456789", 85_000, "December rent"),
                                                           ("telebirr", "0911223355", 12_000, "")]):
            name = transfers.look_up(liya, bank, account)["account_name"]
            t = transfers.create(liya, bank=bank, account=account, name=name, amount=amount, note=note, key=f"demo-bank-{i}")
            transfers.hand_over(t.id)
            transfers.ask(t.id)
        courier = merchants.create_merchant(selam, "Addis Couriers", "transport")
        partners.answer(courier, partners.invite(m, courier.short_code, percent=12, amount=None, every_sale=False).id, True)
        pt = m.partners.get(business=courier)
        p = merchants.initialize(m, amount=150_000, currency="ETB", title="Beans, delivered to Bole",
                                 shares=[{"partner": pt.id}])
        merchants.confirm(liya, p.id, "demo-share-1")
        partners.invite(courier, m.short_code, percent=5, amount=None, every_sale=True)  # waits for Kaldi's answer
        bulk.create(m, owner, "December salaries", [
            {"name": "Liya Mekonen", "account": liya.phone, "amount": 450_000, "note": "December salary"},
            {"name": "Abel Tadesse", "account": abel.phone, "amount": 380_000, "note": "December salary"},
            {"name": "Hiwot Tadesse", "account": "1000123456789", "bank": "cbe", "amount": 120_000, "note": "December salary"},
        ])

    @staticmethod
    def _friends(kaleb: User) -> None:
        """People who pay each other, so "Pay again" has faces in it."""
        liya, abel, selam = (User.objects.get(handle=h) for h in ("liya", "abel", "selamg"))
        with transaction.atomic():
            ledger.transfer(source=ledger.system(AccountKind.FUNDING, "ETB"), destination=ledger.wallet(selam.id, "ETB"),
                            amount=600_000, kind="DEPOSIT", idempotency_key="demo-wallet-selamg")
            for i, (a, b, amount, note) in enumerate([
                    (liya, abel, 15_000, "Lunch"), (abel, liya, 6_000, "Taxi"), (selam, liya, 50_000, "For the wedding gift"),
                    (selam, kaleb, 120_000, "Thanks for dinner"), (abel, kaleb, 8_000, "Football tickets")]):
                ledger.transfer(source=ledger.wallet(a.id, "ETB"), destination=ledger.wallet(b.id, "ETB"), amount=amount,
                                kind="P2P", idempotency_key=f"demo-friends-{i}", metadata={"memo": note})

    def _staff(self, handle: str, name: str, phone: str) -> User:
        """Bilyon's own team: the console at /ops/. Two of them, because corrections need a second person."""
        u, _ = User.objects.get_or_create(handle=handle, defaults={"display_name": name, "phone": phone})
        u.is_staff = True
        set_pin(u, self.pin)
        u.save()
        return u

    def _reviews(self) -> None:
        """Something for the staff to decide: an ID, a trade licence, an unusual payment."""
        from apps.compliance import services as compliance
        from apps.compliance.models import RiskCase

        abel, selam = User.objects.get(handle="abel"), User.objects.get(handle="selamg")
        folder = Path(__file__).resolve().parents[2] / "demo"
        photo = {n: base64.b64encode((folder / f"{n}.jpg").read_bytes()).decode() for n in ("id", "licence")}
        if abel.kyc_level < 2 and not abel.kyc_submissions.exists():
            compliance.submit_kyc(abel, level=2, full_name="Abel Tadesse", date_of_birth=date(1994, 3, 14), id_type="FAYDA",
                                  id_number="482915507731", address="Bole, Addis Ababa", document_base64=photo["id"])
        courier = getattr(selam, "merchant", None)
        if courier and not courier.checks.exists():
            compliance.submit_business(selam, courier, legal_name="Addis Couriers PLC", tax_id="0048291550",
                                       licence_number="BL/AA/14/2210/2017", document_base64=photo["licence"])
        if not RiskCase.objects.exists():
            RiskCase.objects.create(user=abel, amount=320_000, currency="ETB", rule="new_payee", decision="FLAG", score=60,
                                    detail={"payee_id": str(selam.id)})

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        if not settings.BILYON.get("SANDBOX_DEPOSITS"):
            raise CommandError("bilyon_demo only runs where sandbox money is enabled (never in production).")
        self.pin, self.guest_pin = opts["pin"] or self.pin, opts["guest_pin"] or self.guest_pin
        if settings.BILYON["TEST_SYSTEM"] and {self.pin, self.guest_pin} & {Command.pin, Command.guest_pin}:
            raise CommandError("Anybody can reach this server, and the usual demo PINs are in the documentation. "
                               "Choose others with --pin and --guest-pin.")
        for chosen in (self.pin, self.guest_pin):
            validate_new_pin(chosen)
        settings.BILYON["RUN_INLINE"] = True  # this process ends right after: don't leave work to its threads
        rnd = random.Random(7)  # noqa: S311 - deterministic demo data, not security
        with transaction.atomic():
            owner, _ = User.objects.get_or_create(handle="kaldis", defaults={"display_name": "Kaleb Assefa"})
            owner.phone, owner.always_confirm = "+251911000000", True
            set_pin(owner, self.pin)
            owner.save()
            m = Merchant.objects.filter(owner=owner).first() or merchants.create_merchant(
                owner, "Kaldi's Coffee", "food"
            )
            m.support_phone, m.support_email, m.website = (
                "+251111550000",
                "hello@kaldis.example",
                "https://kaldis.example",
            )
            m.verified_at = m.verified_at or timezone.now()
            m.save()
            people = []
            for name, handle in CUSTOMERS:
                u, _ = User.objects.get_or_create(handle=handle, defaults={"display_name": name})
                if not u.phone:
                    u.phone = f"+2519{rnd.randint(10_000_000, 99_999_999)}"
                    u.save(update_fields=["phone"])
                ledger.transfer(
                    source=ledger.system(AccountKind.FUNDING, "ETB"),
                    destination=ledger.wallet(u.id, "ETB"),
                    amount=2_000_000,
                    kind="DEPOSIT",
                    idempotency_key=f"demo-dep-{handle}",
                )
                people.append(u)
            now = timezone.now()
            made = 0
            seeded = Payment.objects.filter(merchant=m, livemode=True).exists()  # re-runs don't add another week
            for day in range(0 if seeded else 7):
                for _ in range(rnd.randint(4, 11)):
                    who = rnd.choice(people)
                    title, amount = rnd.choice(ITEMS)
                    p = merchants.initialize(
                        m,
                        amount=amount,
                        currency="ETB",
                        title=title,
                        channel=rnd.choice([Payment.Channel.BUY_GOODS, Payment.Channel.CHECKOUT, Payment.Channel.PUSH]),
                    )
                    merchants.confirm(who, p.id, f"demo-{p.id}")
                    when = now - timedelta(days=6 - day, hours=rnd.randint(0, 9), minutes=rnd.randint(0, 59))
                    Payment.objects.filter(id=p.id).update(created_at=when, paid_at=when)
                    made += 1
            fresh = Payment.objects.filter(merchant=m, status="SUCCEEDED", livemode=True, amount_refunded=0)
            for p in [] if seeded else fresh.order_by("?")[:2]:
                merchants.refund(m, p.tx_ref, p.amount // 2, "Order partly unavailable")
            if not seeded:
                merchants.initialize(m, amount=35_000, currency="ETB", title="Table 7 (waiting)")
            for i in range(0 if seeded else 6):  # test mode data
                tp = merchants.initialize(
                    m, amount=rnd.choice(ITEMS)[1], currency="ETB", title="Test order", livemode=False
                )
                merchants.simulate(tp.id, "success" if i % 4 else "decline")
            if not m.api_keys.exists():
                merchants.create_keys(m, livemode=True)
                merchants.create_keys(m, livemode=False)
            WebhookEndpoint.objects.get_or_create(
                merchant=m, url="https://kaldis.example/bilyon/webhook", defaults={"secret": "whsec_demo_only"}
            )
            if not seeded:
                self._bills(m)
            from apps.billing.models import Plan

            plan = Plan.objects.filter(merchant=m, name="Coffee club (daily cup)", livemode=True).first() or (
                billing.create_plan(m, name="Coffee club (daily cup)", amount=90_000, currency="ETB")
            )
            for u in people[:3]:
                if not plan.subscriptions.filter(customer=u).exists():
                    billing.subscribe(u, plan.id)
        # Disputes (one waiting for a response, one answered), a teammate and a support teammate
        from apps.disputes import services as disputes
        from apps.disputes.models import Dispute
        from apps.merchants.models import MerchantMember

        paid = list(
            Payment.objects.filter(
                merchant=m, livemode=True, status="SUCCEEDED", customer__isnull=False, amount_refunded=0
            ).order_by("-paid_at")[:2]
        )
        notes = [
            ("NOT_RECEIVED", "Ordered 2 kg of beans for delivery on Saturday. Nothing came and nobody answers."),
            ("DUPLICATE", "I was charged twice for the same breakfast order at the Bole branch."),
        ]
        for p, (reason, note) in zip(paid, notes, strict=False):
            if not Dispute.objects.filter(payment=p).exists():
                d = disputes.open_dispute(p.customer, p.id, reason, note)
                if reason == "DUPLICATE":
                    disputes.respond(
                        m,
                        d.id,
                        "Our POS shows a single charge; the second line is a pre-authorisation "
                        "that was released the same day.",
                        {"receipt_reference": "POS-88213"},
                    )
        for handle, name, phone, role in [
            ("liya", "Liya Mekonnen", "+251911000101", "ADMIN"),
            ("abel", "Abel Tadesse", "+251911000102", "SUPPORT"),
        ]:
            u, _ = User.objects.get_or_create(handle=handle, defaults={"display_name": name, "phone": phone})
            set_pin(u, self.pin)
            u.kyc_level = max(u.kyc_level, 1)  # their name shows as checked when two phones touch
            u.always_confirm = True  # as for everybody who joins with a phone number
            u.save()
            with transaction.atomic():
                ledger.transfer(
                    source=ledger.system(AccountKind.FUNDING, "ETB"),
                    destination=ledger.wallet(u.id, "ETB"),
                    amount=850_000,
                    kind="DEPOSIT",
                    idempotency_key=f"demo-wallet-{handle}",
                )
            MerchantMember.objects.get_or_create(merchant=m, user=u, defaults={"role": role, "invited_by": owner})
        # A verified CBE payout account with one paid payout, and an agent (Liya runs a shop in Bole)
        from apps.agents import services as agents
        from apps.agents.models import Agent
        from apps.settlements import services as settle

        if not settle.accounts(m):
            settle.add_account(m, owner, "cbe", "1000123456789")
            settle.create_payout(m, 500_000, actor=owner, idem="demo-payout-1")
            settle.poll_in_transit(min_age_seconds=0)
            # not today: the first sweep would pay the whole balance out before anybody has seen it
            settle.set_schedule(m, "WEEKLY", weekday=(timezone.localdate().weekday() + 3) % 7, minimum=200_000)
        liya = User.objects.get(handle="liya")
        if not Agent.objects.filter(user=liya).exists():
            staff = self._staff("yohannes", "Yohannes Bekele", "+251911000108")
            agents.create_agent(staff, liya.phone, "Liya Mobile Shop", "Bole, near Edna Mall")
        with transaction.atomic():
            ledger.transfer(
                source=ledger.system(AccountKind.FUNDING, "ETB"),
                destination=agents.float_account(Agent.objects.get(user=liya)),
                amount=2_000_000,
                kind="DEPOSIT",
                idempotency_key="demo-agent-float",
            )
        self._gateway(m, owner)
        self._friends(owner)
        self._staff("sara", "Sara Alemu", "+251911000109")
        self._reviews()
        bal = ledger.get_or_create_account(owner.id, AccountKind.MERCHANT_BALANCE, "ETB")
        bal.refresh_from_db()
        self.stdout.write(
            self.style.SUCCESS(
                f"Demo ready: {m.name} (till {m.short_code}), {made} payments, balance {bal.balance / 100:,.2f} ETB.\n"
                f"Dashboard: /dashboard/  phone 0911000000  PIN {self.pin if settings.DEBUG else 'as you chose'}."
            )
        )
