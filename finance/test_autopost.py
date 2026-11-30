import io
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import F
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from finance import autopost, statements
from finance.models import Account, JournalEntry
from operations import services as ops
from operations.models import MaintenanceBill, MaintenanceExpense
from sales import services as sales
from sales.models import Booking, Customer, Installment, Payment
from society.models import Block, Phase, Plot, Society

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        society = Society.objects.create(name="Green Valley")
        block = Block.objects.create(
            phase=Phase.objects.create(society=society, name="Phase 1"),
            name="A"
        )
        self.plot = Plot.objects.create(
            block=block, plot_number="A-1", size_marla=5, price=1000000
        )
        self.customer = Customer.objects.create(
            full_name="Ali Khan",
            phone="0300-1234567",
            email="ali@example.com",
            cnic="33100-1234567-1"
        )
        self.admin = User.objects.create_user(
            "admin1", password="pass12345", role="society_admin"
        )
        User.objects.create_user("guard1", password="pass12345", role="security_guard")

        self.booking = sales.confirm_booking(Booking(
            customer=self.customer,
            plot=self.plot,
            total_price=1000000,
            booking_amount=100000,
            down_payment=100000,
            num_installments=4,
            first_due_date=self.today + timedelta(days=30)
        ))

    def bal(self, code):
        return statements.account_balance(Account.objects.get(code=code))

    def installment(self, number=1):
        return self.booking.installments.get(number=number)

    def pay(self, method="cash", reference=""):
        return sales.record_payment(self.installment(), method, reference, self.admin)

    def entry(self, key):
        return JournalEntry.objects.get(source_key=key)

    def pay_everything(self):
        Installment.objects.filter(booking=self.booking).update(
            status=Installment.Status.PAID,
            paid_amount=F("amount")
        )


class PaymentPostingTests(Base):
    def test_booking_confirmation_posts_the_initial_amount(self):
        e = self.entry(f"booking:{self.booking.pk}")
        self.assertEqual(
            (e.voucher, e.total, e.party, e.date),
            ("auto", 200000, "Ali Khan", self.today)
        )
        self.assertEqual((self.bal("1001"), self.bal("4001")), (200000, 200000))

        plot = Plot.objects.create(
            block=self.plot.block, plot_number="A-2", size_marla=5, price=1000000
        )
        free = sales.confirm_booking(Booking(
            customer=self.customer,
            plot=plot,
            total_price=1000000,
            first_due_date=self.today + timedelta(days=30)
        ))
        self.assertFalse(
            JournalEntry.objects.filter(source_key=f"booking:{free.pk}").exists()
        )  # nothing was paid

    def test_cash_payment_splits_the_late_fee(self):
        inst = self.installment()
        Installment.objects.filter(pk=inst.pk).update(
            due_date=self.today - timedelta(days=10)
        )
        payment = self.pay("cash")

        lines = {
            l.account.code: (l.debit, l.credit)
            for l in self.entry(f"payment:{payment.pk}").lines.select_related("account")
        }

        self.assertEqual(
            lines,
            {"1001": (205000, 0), "4001": (0, 200000), "4002": (0, 5000)}
        )
        self.assertEqual(
            self.entry(f"payment:{payment.pk}").reference, payment.receipt_no
        )
        self.assertEqual(
            (self.bal("1001"), self.bal("4001"), self.bal("4002")),
            (405000, 400000, 5000)
        )
        rows = statements.trial_balance(self.today)
        self.assertEqual(sum(d for _, d, _ in rows), sum(c for _, _, c in rows))

    def test_bank_payment_goes_to_the_bank_account(self):
        self.pay("bank", "TX-1")
        self.assertEqual((self.bal("1002"), self.bal("1001")), (200000, 200000))

    def test_cheque_is_posted_only_when_verified(self):
        self.pay("cheque", "CH-1")
        self.assertFalse(
            JournalEntry.objects.filter(source_key__startswith="payment:").exists()
        )
        payment = Payment.objects.get()
        sales.verify_payment(payment, self.admin)
        sales.verify_payment(payment, self.admin)  # a second click changes nothing
        self.assertEqual(
            JournalEntry.objects.filter(source_key__startswith="payment:").count(), 1
        )
        self.assertEqual(self.bal("1002"), 200000)

    def test_refund_reverses_the_entry(self):
        payment = Payment.objects.get(pk=self.pay("cash").pk)
        sales.refund_payment(payment, "Customer request")

        original = self.entry(f"payment:{payment.pk}")
        self.assertTrue(original.is_reversed)
        self.assertEqual((self.bal("1001"), self.bal("4001")), (200000, 200000))

        reversal = JournalEntry.objects.get(reversal_of=original)
        self.assertTrue(reversal.memo.startswith("Refund of RC-"))
        self.assertIn("Customer request", reversal.memo)

    def test_rejected_cheque_posts_nothing(self):
        payment = self.pay("cheque", "CH-9")
        sales.reject_payment(payment, "Bounced")
        self.assertEqual(JournalEntry.objects.count(), 1)  # only the booking entry
        self.assertEqual(self.bal("1002"), 0)

    def test_a_ledger_failure_never_blocks_the_payment(self):
        with mock.patch(
            "finance.autopost.payment_verified",
            side_effect=RuntimeError("boom")
        ), self.assertLogs("sales.services", level="ERROR"):
            self.pay("cash")

        self.assertEqual(Payment.objects.get().status, "verified")
        self.assertEqual(self.installment().status, "paid")
        self.assertFalse(
            JournalEntry.objects.filter(source_key__startswith="payment:").exists()
        )


class OtherModulesPostingTests(Base):
    def test_maintenance_payment(self):
        bill = MaintenanceBill.objects.create(
            plot=self.plot,
            customer=self.customer,
            period=self.today.replace(day=1),
            amount=2500,
            due_date=self.today + timedelta(days=5)
        )
        ops.pay_maintenance_bill(bill, "cash", "R1", self.admin)

        e = self.entry(f"mbill:{bill.pk}")
        self.assertEqual((e.total, e.party), (2500, "Ali Khan"))
        self.assertEqual((self.bal("1001"), self.bal("4005")), (202500, 2500))

    def test_maintenance_expense(self):
        expense = ops.save_expense(MaintenanceExpense(
            category="water",
            description="Tanker",
            amount=1000,
            spent_on=self.today,
            vendor="Al-Noor"
        ))
        e = self.entry(f"mexp:{expense.pk}")
        self.assertEqual((e.party, e.total), ("Al-Noor", 1000))
        self.assertEqual((self.bal("5003"), self.bal("1001")), (1000, 199000))

    def test_expense_form_posts_to_the_ledger(self):
        self.client.login(username="admin1", password="pass12345")
        r = self.client.post(reverse("operations:maintenance_expenses"), {
            "category": "electricity",
            "description": "Street lights",
            "amount": "40000",
            "spent_on": self.today.isoformat(),
            "vendor": "LESCO",
            "reference": "INV-9"
        })
        self.assertEqual(r.status_code, 302)

        e = JournalEntry.objects.get(source_key__startswith="mexp:")
        self.assertEqual((e.total, e.reference), (40000, "INV-9"))
        self.assertEqual(self.bal("5002"), 40000)

    def test_transfer_fee(self):
        t = ops.create_transfer(
            self.booking,
            new_owner_name="Sara Ahmed",
            new_owner_cnic="33100-7654321-9",
            new_owner_phone="03007654321",
            user=self.admin
        )
        ops.clear_dues(t)
        ops.record_fee(t, "cash", "F-1")

        self.assertEqual(t.fee_amount, 20000)  # 2% of 1,000,000

        e = self.entry(f"transfer:{t.pk}")
        self.assertEqual((e.total, e.party, e.reference), (20000, "Sara Ahmed", "F-1"))
        self.assertEqual((self.bal("1001"), self.bal("4003")), (220000, 20000))

    @override_settings(POSSESSION_CHARGE_PER_MARLA=1000)
    def test_possession_charges(self):
        self.pay_everything()
        req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        ops.possession_inspect(req, self.admin, True, "OK")
        ops.possession_record_charges(req, "bank", "B-1")

        self.assertEqual(self.entry(f"possession:{req.pk}").total, 5000)
        self.assertEqual((self.bal("1002"), self.bal("4004")), (5000, 5000))

    @override_settings(POSSESSION_CHARGE_PER_MARLA=0)
    def test_no_entry_when_there_are_no_possession_charges(self):
        self.pay_everything()
        req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        ops.possession_inspect(req, self.admin, True, "OK")

        req.refresh_from_db()
        self.assertEqual(req.status, "charges_paid")
        self.assertFalse(
            JournalEntry.objects.filter(source_key__startswith="possession:").exists()
        )


class CatchUpTests(Base):
    def make_activity(self):
        self.pay("cash", "")

        bill = MaintenanceBill.objects.create(
            plot=self.plot,
            customer=self.customer,
            period=self.today.replace(day=1),
            amount=2500,
            due_date=self.today + timedelta(days=5)
        )
        ops.pay_maintenance_bill(bill, "cash", "", self.admin)
        ops.save_expense(MaintenanceExpense(
            category="water",
            description="Tanker",
            amount=1000,
            spent_on=self.today
        ))

        return self.bal("1001")

    def test_backfill_posts_what_is_missing_exactly_once(self):
        cash_before = self.make_activity()  # booking + payment + bill + expense = 4 entries

        JournalEntry.objects.all().delete()

        self.assertEqual(autopost.missing_count(), 4)

        out = io.StringIO()
        call_command("post_missing_entries", stdout=out)
        self.assertIn("Posted 4", out.getvalue())
        self.assertEqual(autopost.missing_count(), 0)
        self.assertEqual(self.bal("1001"), cash_before)

        again = io.StringIO()
        call_command("post_missing_entries", stdout=again)
        self.assertIn("Nothing to post", again.getvalue())
        self.assertEqual(JournalEntry.objects.count(), 4)

    def test_dry_run_saves_nothing(self):
        self.make_activity()

        JournalEntry.objects.all().delete()

        out = io.StringIO()
        call_command("post_missing_entries", "--dry-run", stdout=out)
        self.assertIn("Would post 4", out.getvalue())
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_refunded_payments_are_not_backfilled(self):
        sales.refund_payment(
            Payment.objects.get(pk=self.pay("cash").pk), "Mistake"
        )

        # Delete reversal entries first because reversal_of uses PROTECT.
        JournalEntry.objects.filter(reversal_of__isnull=False).delete()
        JournalEntry.objects.all().delete()

        self.assertEqual(
            autopost.missing_count(), 1
        )  # only the booking: the refunded payment nets to nothing

    def test_finance_page_warns_and_posts_on_request(self):
        JournalEntry.objects.all().delete()

        self.client.login(username="admin1", password="pass12345")
        self.assertContains(
            self.client.get(reverse("finance:home")), "not in the ledger yet"
        )

        r = self.client.post(reverse("finance:post_missing"))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(autopost.missing_count(), 0)
        self.assertNotContains(
            self.client.get(reverse("finance:home")), "not in the ledger yet"
        )

    def test_guard_cannot_post(self):
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(
            self.client.post(reverse("finance:post_missing")).status_code, 403
        )