import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from crm import services
from reports import builders
from sales.models import Booking, Customer, Installment, Payment
from society.models import Block, Phase, Plot, Society

User = get_user_model()


class ReportTests(TestCase):
    def setUp(self):
        society = Society.objects.create(name="Test Society")
        phase = Phase.objects.create(society=society, name="Phase 1")
        block = Block.objects.create(phase=phase, name="A")
        self.plot1 = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=1000000)
        Plot.objects.create(block=block, plot_number="A-2", size_marla=10, price=2000000, status="sold")
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.guard = User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.today = timezone.localdate()

    def test_plot_availability_counts(self):
        data = builders.plot_availability(None, None)
        self.assertEqual(data["rows"][0], ["Phase 1", "A", 2, 1, 0, 1, 0])
        self.assertEqual(data["footer"][2], 2)

    def test_page_opens_for_admin(self):
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("reports:report", args=["plots"]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Phase 1")

    def test_guard_is_blocked(self):
        self.client.login(username="guard1", password="pass12345")
        r = self.client.get(reverse("reports:report", args=["plots"]))
        self.assertEqual(r.status_code, 403)

    def test_unknown_report_is_404(self):
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("reports:report", args=["nope"]))
        self.assertEqual(r.status_code, 404)

    def test_excel_export(self):
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("reports:export", args=["plots"]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws["A4"].value, "Phase")
        self.assertEqual(ws["A5"].value, "Phase 1")

    def _booking(self):
        customer = Customer.objects.create(full_name="Ali Khan", phone="03001234567", cnic="33100-1234567-1")
        return Booking.objects.create(customer=customer, plot=self.plot1, total_price=1000000,
                                      first_due_date=self.today)

    def test_overdue_dues_include_late_fee(self):
        booking = self._booking()
        Installment.objects.create(booking=booking, number=1, amount=50000,
                                   due_date=self.today - timedelta(days=10))
        data = builders.pending_dues(None, None)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["rows"][0][6], 10)       # days overdue
        self.assertEqual(data["rows"][0][7], 55000)    # 50,000 + 5,000 flat late fee

    def test_collection_counts_only_verified(self):
        booking = self._booking()
        inst = Installment.objects.create(booking=booking, number=1, amount=50000, due_date=self.today)
        Payment.objects.create(booking=booking, installment=inst, amount=50000, status="verified", paid_on=self.today)
        Payment.objects.create(booking=booking, installment=inst, amount=99999, status="pending", paid_on=self.today)
        data = builders.payments_collection(self.today, self.today)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["footer"][6], 50000)

    def test_lead_performance_and_sources(self):
        manager = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        User.objects.create_user("ali", password="pass12345", role="sales_executive")
        services.create_lead(manager, name="L1", phone="03001111111", source="facebook")
        services.create_lead(manager, name="L2", phone="03002222222", source="whatsapp")
        perf = builders.lead_performance(self.today, self.today)
        self.assertEqual(perf["rows"][0][1], 2)
        sources = dict((r[0], r[1]) for r in builders.leads_by_source(self.today, self.today)["rows"])
        self.assertEqual(sources["Facebook"], 1)
        self.assertEqual(sources["WhatsApp"], 1)