import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from notifications.models import Notification
from operations import services as ops
from operations.models import MaintenanceBill, MaintenanceExpense, PossessionRequest
from reports import builders
from sales import services as sales
from sales.models import Booking, Customer
from society.models import Block, Phase, Plot, Society

User = get_user_model()
RATES = {"residential": 500, "commercial": 1000}


@override_settings(MAINTENANCE_RATE_PER_MARLA=RATES, MAINTENANCE_DUE_DAY=10)
class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.period = self.today.replace(day=1)
        society = Society.objects.create(name="Green Valley")
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="Phase 1"), name="A")
        self.p1 = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=1000000,
                                      possession_status="possessed")
        self.p2 = Plot.objects.create(block=block, plot_number="A-2", size_marla=10, price=2000000,
                                      category="commercial", possession_status="possessed")
        self.p3 = Plot.objects.create(block=block, plot_number="A-3", size_marla=5, price=1000000)   # not handed over
        self.ali = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567",
                                           email="ali@example.com", cnic="33100-1234567-1")
        self.sara = Customer.objects.create(full_name="Sara Ahmed", phone="0300-7654321",
                                            email="sara@example.com", cnic="33100-7654321-9")
        self.b1 = self.book(self.ali, self.p1)
        self.b2 = self.book(self.sara, self.p2)
        self.book(self.ali, self.p3)
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")

    def book(self, customer, plot):
        return sales.confirm_booking(Booking(
            customer=customer, plot=plot, total_price=plot.price, booking_amount=plot.price // 10,
            down_payment=plot.price // 10, num_installments=4, first_due_date=self.today + timedelta(days=30)))

    def bill(self, plot=None, customer=None, **kw):
        data = {"plot": plot or self.p1, "customer": customer or self.ali, "period": self.period,
                "amount": 2500, "due_date": self.today + timedelta(days=5)}
        data.update(kw)
        return MaintenanceBill.objects.create(**data)


class BillingTests(Base):
    def test_generates_bills_for_handed_over_plots_only(self):
        result = ops.generate_maintenance_bills(self.period)
        self.assertEqual(result, {"created": 2, "existing": 0, "skipped": 0})
        b1 = MaintenanceBill.objects.get(plot=self.p1)
        self.assertEqual((b1.amount, b1.customer, b1.due_date), (2500, self.ali, self.period.replace(day=10)))
        self.assertEqual(MaintenanceBill.objects.get(plot=self.p2).amount, 10000)      # 10 marla x 1,000
        self.assertFalse(MaintenanceBill.objects.filter(plot=self.p3).exists())

    def test_generation_is_idempotent(self):
        ops.generate_maintenance_bills(self.period)
        result = ops.generate_maintenance_bills(self.period)
        self.assertEqual(result, {"created": 0, "existing": 2, "skipped": 0})
        self.assertEqual(MaintenanceBill.objects.count(), 2)
        self.assertEqual(Notification.objects.filter(body__contains="maintenance bill").count(), 4)

    def test_future_month_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "future"):
            ops.generate_maintenance_bills((self.period + timedelta(days=32)).replace(day=1))

    def test_month_before_possession_is_skipped(self):
        PossessionRequest.objects.create(booking=self.b1, status="handed_over", possession_date=self.today,
                                         handed_over_at=timezone.now())
        previous = (self.period - timedelta(days=1)).replace(day=1)
        result = ops.generate_maintenance_bills(previous)
        self.assertEqual((result["created"], result["skipped"]), (1, 1))
        self.assertTrue(MaintenanceBill.objects.filter(plot=self.p2, period=previous).exists())
        # this month: p1 is billed from its own month, p2 for this month
        self.assertEqual(ops.generate_maintenance_bills(self.period)["created"], 2)

    @override_settings(MAINTENANCE_RATE_PER_MARLA={})
    def test_no_rate_means_no_bill(self):
        result = ops.generate_maintenance_bills(self.period)
        self.assertEqual((result["created"], result["skipped"]), (0, 2))

    def test_bill_goes_to_the_current_owner(self):
        Booking.objects.filter(pk=self.b1.pk).update(customer=self.sara)
        ops.generate_maintenance_bills(self.period)
        self.assertEqual(MaintenanceBill.objects.get(plot=self.p1).customer, self.sara)

    def test_pay_bill(self):
        bill = self.bill()
        paid = ops.pay_maintenance_bill(bill, "cash", "R-1", self.admin)
        self.assertEqual((paid.status, paid.paid_on, paid.method, paid.received_by), ("paid", self.today, "cash", self.admin))
        self.assertEqual(paid.payment_reference, "R-1")
        self.assertEqual(Notification.objects.filter(body__contains="towards maintenance bill").count(), 2)
        with self.assertRaisesMessage(ValidationError, "not waiting"):
            ops.pay_maintenance_bill(bill, "cash", "", self.admin)

    def test_pay_needs_a_valid_method(self):
        with self.assertRaisesMessage(ValidationError, "how the bill was paid"):
            ops.pay_maintenance_bill(self.bill(), "barter", "", self.admin)

    def test_waive_needs_a_reason_and_blocks_payment(self):
        bill = self.bill()
        with self.assertRaisesMessage(ValidationError, "reason"):
            ops.waive_maintenance_bill(bill, "  ")
        waived = ops.waive_maintenance_bill(bill, "Plot owner is a society employee")
        self.assertEqual(waived.status, "waived")
        with self.assertRaises(ValidationError):
            ops.pay_maintenance_bill(bill, "cash", "", self.admin)

    def test_overdue_property(self):
        bill = self.bill(due_date=self.today - timedelta(days=1))
        self.assertTrue(bill.is_overdue)
        self.assertEqual(bill.days_overdue, 1)
        paid = ops.pay_maintenance_bill(bill, "cash", "", self.admin)
        self.assertFalse(paid.is_overdue)

    def test_generate_command(self):
        out = io.StringIO()
        call_command("generate_maintenance_bills", "--month", self.period.strftime("%Y-%m"), stdout=out)
        self.assertIn("Created 2", out.getvalue())
        with self.assertRaises(CommandError):
            call_command("generate_maintenance_bills", "--month", "2026-13")


class MaintenanceViewTests(Base):
    def test_list_page_and_filters(self):
        self.bill()                                                    # A-1, due in 5 days: not overdue
        prev = (self.period - timedelta(days=1)).replace(day=1)
        self.bill(plot=self.p2, customer=self.sara, period=prev, amount=10000,
                  due_date=self.today - timedelta(days=3))             # A-2, overdue
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("operations:maintenance_list"))
        self.assertContains(r, "A-1")
        self.assertContains(r, "Ali Khan")
        overdue = self.client.get(reverse("operations:maintenance_list"), {"month": "all", "status": "overdue"})
        self.assertNotContains(overdue, "A-1")
        self.assertContains(overdue, "A-2")
        self.assertContains(self.client.get(reverse("operations:maintenance_list"), {"month": "all", "q": "Sara"}), "A-2")

    def test_generate_view(self):
        self.client.login(username="admin1", password="pass12345")
        r = self.client.post(reverse("operations:maintenance_generate"), {"month": self.period.strftime("%Y-%m")})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(MaintenanceBill.objects.count(), 2)

    def test_roles_on_bill_actions(self):
        bill = self.bill()
        User.objects.create_user("rec", password="pass12345", role="receptionist")
        User.objects.create_user("acc", password="pass12345", role="accountant")
        pay = reverse("operations:maintenance_bill_action", args=[bill.pk, "pay"])
        waive = reverse("operations:maintenance_bill_action", args=[bill.pk, "waive"])
        generate = reverse("operations:maintenance_generate")
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.post(waive, {"reason": "x"}).status_code, 403)    # only the admin waives
        self.client.login(username="rec", password="pass12345")
        self.assertEqual(self.client.post(generate, {"month": self.period.strftime("%Y-%m")}).status_code, 403)
        self.assertEqual(self.client.post(pay, {"method": "cash"}).status_code, 302)
        bill.refresh_from_db()
        self.assertEqual(bill.status, "paid")
        other = self.bill(plot=self.p2, customer=self.sara, period=(self.period - timedelta(days=1)).replace(day=1))
        self.client.login(username="admin1", password="pass12345")
        waive_other = reverse("operations:maintenance_bill_action", args=[other.pk, "waive"])
        self.assertEqual(self.client.post(waive_other, {"reason": "Staff plot"}).status_code, 302)
        other.refresh_from_db()
        self.assertEqual(other.status, "waived")

    def test_guard_is_blocked(self):
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("operations:maintenance_list")).status_code, 403)

    def test_expenses_page_and_form(self):
        User.objects.create_user("rec", password="pass12345", role="receptionist")
        self.client.login(username="admin1", password="pass12345")
        data = {"category": "electricity", "description": "Street light bill", "amount": "40000",
                "spent_on": self.today.isoformat(), "vendor": "LESCO", "reference": "INV-9"}
        r = self.client.post(reverse("operations:maintenance_expenses"), data)
        self.assertEqual(r.status_code, 302)
        expense = MaintenanceExpense.objects.get()
        self.assertEqual((expense.amount, expense.recorded_by), (40000, self.admin))
        bad = self.client.post(reverse("operations:maintenance_expenses"), {**data, "amount": "0"})
        self.assertContains(bad, "more than zero")
        self.assertEqual(MaintenanceExpense.objects.count(), 1)
        self.assertContains(self.client.get(reverse("operations:maintenance_expenses")), "Street light bill")
        self.client.login(username="rec", password="pass12345")
        self.assertEqual(self.client.get(reverse("operations:maintenance_expenses")).status_code, 200)
        self.assertEqual(self.client.post(reverse("operations:maintenance_expenses"), data).status_code, 403)


class MaintenanceReportTests(Base):
    def test_pending_dues_report(self):
        self.bill(due_date=self.today - timedelta(days=3))
        self.bill(plot=self.p2, customer=self.sara, amount=10000, due_date=self.today + timedelta(days=3))   # not overdue
        data = builders.maintenance_dues(None, None)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual((data["rows"][0][1], data["rows"][0][6], data["rows"][0][7]), ("A-1", 3, 2500))
        self.assertEqual(data["footer"][7], 2500)

    def test_income_vs_expenses_report(self):
        ops.pay_maintenance_bill(self.bill(), "cash", "", self.admin)
        MaintenanceExpense.objects.create(category="water", description="Tanker", amount=1000, spent_on=self.today)
        data = builders.maintenance_fund(self.today, self.today)
        self.assertEqual(data["rows"], [["Maintenance collected from residents", "Income", 2500],
                                        ["Water supply", "Expense", 1000]])
        self.assertEqual(data["footer"][2], 1500)