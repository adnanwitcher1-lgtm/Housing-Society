import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from crm import services
from crm.models import Lead, LeadActivity
from reports import builders

User = get_user_model()


class CallingReportTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        self.ali = User.objects.create_user("ali", password="pass12345", role="sales_executive")
        self.bilal = User.objects.create_user("bilal", password="pass12345", role="sales_executive")
        self.today = timezone.localdate()
        self.d_from, self.d_to = self.today - timedelta(days=1), self.today + timedelta(days=1)
        self.l1, self.l2, self.l3 = (Lead.objects.create(name=f"Lead {i}", phone=f"0300111000{i}") for i in range(3))

    def make_calls(self):
        services.add_note(self.l1, self.ali, "Wants a visit", call=True, outcome="connected", response="interested")
        services.add_note(self.l2, self.ali, "", call=True, outcome="no_answer")
        services.add_note(self.l3, self.ali, "", call=True, outcome="busy")
        services.add_note(self.l1, self.bilal, "Call later", call=True, outcome="connected", response="call_back")

    def make_followups(self):
        now = timezone.now()
        services.add_followup(self.l1, self.ali, now - timedelta(hours=1), "missed one")
        done = services.add_followup(self.l1, self.ali, now - timedelta(hours=2), "done one")
        services.complete_followup(done, self.ali)
        services.add_followup(self.l2, self.ali, now + timedelta(hours=2), "pending one")

    def test_calling_by_executive(self):
        self.make_calls()
        self.make_followups()
        data = builders.calling_by_executive(self.d_from, self.d_to)
        self.assertEqual(data["rows"][0], ["ali", 3, 1, 2, 0, 1, 0, 0, 33, 3, 1, 1, 1])
        self.assertEqual(data["rows"][1], ["bilal", 1, 1, 0, 0, 0, 1, 0, 100, 0, 0, 0, 0])
        self.assertEqual(data["footer"], ["TOTAL", 4, 2, 2, 0, 1, 1, 0, 50, 3, 1, 1, 1])

    def test_legacy_calls_counted_as_result_not_set(self):
        LeadActivity.objects.create(lead=self.l1, user=self.ali, kind="call", text="old call")
        row = builders.calling_by_executive(self.d_from, self.d_to)["rows"][0]
        self.assertEqual((row[1], row[4]), (1, 1))

    def test_calling_by_day(self):
        self.make_calls()
        data = builders.calling_by_day(self.d_from, self.d_to)
        self.assertEqual(data["rows"], [[self.today.strftime("%d-%b-%Y"), 4, 2, 2, 0, 1, 1, 0, 50]])

    def test_pages_and_permissions(self):
        self.make_calls()
        self.client.login(username="mgr", password="pass12345")
        r = self.client.get(reverse("reports:report", args=["calling"]),
                            {"from": self.d_from.isoformat(), "to": self.d_to.isoformat()})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "ali")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("reports:report", args=["calling"])).status_code, 403)

    def test_excel_export(self):
        self.make_calls()
        self.client.login(username="mgr", password="pass12345")
        r = self.client.get(reverse("reports:export", args=["calling"]),
                            {"from": self.d_from.isoformat(), "to": self.d_to.isoformat()})
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws["A4"].value, "Executive")
        self.assertEqual(ws["A5"].value, "ali")