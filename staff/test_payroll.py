from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from finance import autopost, statements
from finance.models import Account, JournalEntry
from reports import builders
from staff import payroll, services
from staff.models import Department, Designation, Employee, Payslip

User = get_user_model()
MAR = date(2026, 3, 1)             # a Sunday; March 2026 has 26 working days (5 Sundays off)


def d(day):
    return date(2026, 3, day)


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.acc = User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.dept = Department.objects.create(name="Operations")
        self.post = Designation.objects.create(department=self.dept, name="Supervisor")
        self.ali = self.employee("Ali Raza", "33100-1111111-1")
        self.sana = self.employee("Sana Malik", "33100-2222222-2")

    def employee(self, name, cnic, join=date(2026, 1, 5), basic=52000, **kw):
        return Employee.objects.create(full_name=name, cnic=cnic, phone="0300-1234567", department=self.dept,
                                       designation=self.post, join_date=join, basic_salary=basic, **kw)

    def generate(self):
        return payroll.generate_payroll(MAR, self.admin)

    def slip(self, employee=None):
        return Payslip.objects.get(employee=employee or self.ali, period=MAR)

    def mark(self, day, status, employee=None):
        services.save_sheet(day, {(employee or self.ali).pk: (status, "")}, self.admin)

    def leave(self, kind, start, end):
        return services.decide_leave(
            services.request_leave(self.ali, kind=kind, start_date=start, end_date=end, user=self.admin), self.admin, True)

    def bal(self, code):
        return statements.account_balance(Account.objects.get(code=code))


class CalculationTests(Base):
    def test_full_month_without_attendance_is_paid_in_full(self):
        result = self.generate()
        self.assertEqual(result, {"created": 2, "updated": 0, "locked": 0, "skipped": 0, "failed": []})
        s = self.slip()
        self.assertEqual((s.month_days, s.scheduled_days, s.unmarked_days), (26, 26, 26))
        self.assertEqual((s.earned, s.deduction, s.net_pay, s.status), (52000, 0, 52000, "draft"))
        self.assertEqual((s.reference, s.month_label), (f"PS-{s.pk:04d}", "March 2026"))
        self.generate()
        self.assertEqual(Payslip.objects.count(), 2)                 # running it again creates nothing new

    def test_deductions_for_absence_half_day_and_unpaid_leave(self):
        self.mark(d(2), "absent")
        self.mark(d(3), "absent")
        self.mark(d(4), "half_day")
        self.mark(d(5), "late")
        self.leave("unpaid", d(9), d(10))
        self.leave("annual", d(12), d(12))
        self.generate()
        s = self.slip()
        self.assertEqual((s.absent_days, s.half_days, s.late_days, s.present_days), (2, 1, 1, 1))
        self.assertEqual((s.unpaid_leave_days, s.paid_leave_days, s.unmarked_days), (2, 1, 19))
        self.assertEqual((s.earned, s.deduction, s.net_pay), (52000, 9000, 43000))      # 4.5 days x 2,000

    def test_mid_month_joiner_is_paid_only_for_the_days_employed(self):
        self.employee("New Joiner", "33100-3333333-3", join=d(16))
        self.generate()
        s = self.slip(Employee.objects.get(full_name="New Joiner"))
        self.assertEqual((s.scheduled_days, s.month_days, s.earned, s.net_pay), (14, 26, 28000, 28000))

    def test_mid_month_leaver_is_paid_up_to_the_last_day(self):
        self.employee("Leaver", "33100-4444444-4", status="left", leave_date=d(13))
        self.generate()
        s = self.slip(Employee.objects.get(full_name="Leaver"))
        self.assertEqual((s.scheduled_days, s.earned, s.net_pay), (11, 22000, 22000))

    def test_people_not_employed_in_the_month_get_no_payslip(self):
        self.employee("Next Month", "33100-5555555-5", join=date(2026, 4, 6))
        self.employee("Gone", "33100-6666666-6", status="left", leave_date=date(2026, 2, 20))
        self.generate()
        self.assertEqual(sorted(Payslip.objects.values_list("employee__full_name", flat=True)), ["Ali Raza", "Sana Malik"])

    def test_zero_salary_is_skipped(self):
        self.employee("Volunteer", "33100-7777777-7", basic=0)
        result = self.generate()
        self.assertEqual((result["created"], result["skipped"]), (2, 1))

    def test_future_month_is_refused(self):
        future = (self.today.replace(day=1) + timedelta(days=32)).replace(day=1)
        with self.assertRaisesMessage(ValidationError, "future"):
            payroll.generate_payroll(future, self.admin)

    def test_regenerating_a_draft_keeps_the_adjustments(self):
        self.generate()
        payroll.adjust_payslip(self.slip(), allowances=5000, other_deductions=2000, note="Eid bonus less advance")
        self.mark(d(2), "absent")
        result = self.generate()
        self.assertEqual((result["created"], result["updated"], result["locked"]), (0, 2, 0))
        s = self.slip()
        self.assertEqual((s.deduction, s.allowances, s.other_deductions, s.net_pay), (2000, 5000, 2000, 53000))
        self.assertEqual(s.adjustment_note, "Eid bonus less advance")


class WorkflowTests(Base):
    def test_adjustment_rules(self):
        self.generate()
        with self.assertRaisesMessage(ValidationError, "negative"):
            payroll.adjust_payslip(self.slip(), allowances=-1, other_deductions=0)
        with self.assertRaisesMessage(ValidationError, "negative"):
            payroll.adjust_payslip(self.slip(), allowances=0, other_deductions=60000)
        payroll.approve_payslip(self.slip(), self.admin)
        with self.assertRaisesMessage(ValidationError, "draft"):
            payroll.adjust_payslip(self.slip(), allowances=1, other_deductions=0)

    def test_a_month_must_end_before_it_is_approved(self):
        current = self.today.replace(day=1)
        payroll.generate_payroll(current, self.admin)
        slip = Payslip.objects.get(employee=self.ali, period=current)
        with self.assertRaisesMessage(ValidationError, "after the month has ended"):
            payroll.approve_payslip(slip, self.admin)
        with self.assertRaisesMessage(ValidationError, "after the month has ended"):
            payroll.approve_all(current, self.admin)

    def test_approve_reopen_pay_flow_and_ledger(self):
        self.generate()
        s = self.slip()
        payroll.approve_payslip(s, self.admin)
        self.assertEqual(self.slip().status, "approved")
        self.assertEqual(self.slip().approved_by, self.admin)
        payroll.reopen_payslip(s)
        self.assertEqual((self.slip().status, self.slip().approved_by), ("draft", None))
        payroll.adjust_payslip(s, allowances=1000, other_deductions=0)
        payroll.approve_payslip(s, self.admin)
        paid = payroll.pay_payslip(s, self.admin, "cash")
        self.assertEqual((paid.status, paid.paid_on, paid.method, paid.paid_by, paid.net_pay),
                         ("paid", self.today, "cash", self.admin, 53000))
        entry = JournalEntry.objects.get(source_key=f"salary:{paid.pk}")
        lines = {l.account.code: (l.debit, l.credit) for l in entry.lines.select_related("account")}
        self.assertEqual(lines, {"5001": (53000, 0), "1001": (0, 53000)})
        self.assertEqual((entry.party, entry.voucher), ("Ali Raza", "auto"))
        self.assertEqual((self.bal("5001"), self.bal("1001")), (53000, -53000))
        with self.assertRaisesMessage(ValidationError, "Only an approved"):
            payroll.pay_payslip(s, self.admin, "cash")
        with self.assertRaisesMessage(ValidationError, "Only an approved"):
            payroll.reopen_payslip(s)
        result = self.generate()                                   # a paid payslip is never touched again
        self.assertEqual((result["updated"], result["locked"]), (1, 1))
        self.assertEqual(self.slip().net_pay, 53000)

    def test_payment_rules(self):
        self.generate()
        s = self.slip()
        with self.assertRaisesMessage(ValidationError, "approved"):
            payroll.pay_payslip(s, self.admin, "cash")
        payroll.approve_payslip(s, self.admin)
        with self.assertRaisesMessage(ValidationError, "transaction"):
            payroll.pay_payslip(s, self.admin, "bank", "")
        with self.assertRaisesMessage(ValidationError, "how the salary"):
            payroll.pay_payslip(s, self.admin, "barter", "x")
        payroll.pay_payslip(s, self.admin, "bank", "TX-9")
        self.assertEqual((self.bal("1002"), self.bal("1001")), (-52000, 0))
        self.assertEqual(JournalEntry.objects.get(source_key__startswith="salary:").reference, "TX-9")

    def test_approve_all_and_pay_all(self):
        self.generate()
        self.assertEqual(payroll.approve_all(MAR, self.admin), 2)
        with self.assertRaisesMessage(ValidationError, "cash or bank"):
            payroll.pay_all(MAR, self.admin, "cheque")
        self.assertEqual(payroll.pay_all(MAR, self.admin, "bank"), 2)
        self.assertEqual(Payslip.objects.filter(status="paid").count(), 2)
        self.assertEqual(JournalEntry.objects.filter(source_key__startswith="salary:").count(), 2)
        self.assertEqual(self.bal("1002"), -104000)
        self.assertEqual((payroll.approve_all(MAR, self.admin), payroll.pay_all(MAR, self.admin, "bank")), (0, 0))

    def test_a_ledger_failure_never_blocks_the_salary_and_can_be_caught_up(self):
        self.generate()
        payroll.approve_payslip(self.slip(), self.admin)
        with mock.patch("finance.autopost.salary_paid", side_effect=RuntimeError("boom")), \
                self.assertLogs("staff.payroll", level="ERROR"):
            payroll.pay_payslip(self.slip(), self.admin, "cash")
        self.assertEqual(self.slip().status, "paid")
        self.assertFalse(JournalEntry.objects.filter(source_key__startswith="salary:").exists())
        self.assertEqual(autopost.missing_count(), 1)
        autopost.post_missing()
        self.assertEqual(JournalEntry.objects.filter(source_key__startswith="salary:").count(), 1)
        self.assertEqual(autopost.missing_count(), 0)

    def test_a_zero_net_salary_posts_nothing(self):
        self.generate()
        payroll.adjust_payslip(self.slip(), allowances=0, other_deductions=52000)
        payroll.approve_payslip(self.slip(), self.admin)
        paid = payroll.pay_payslip(self.slip(), self.admin, "cash")
        self.assertEqual((paid.status, paid.net_pay), ("paid", 0))
        self.assertFalse(JournalEntry.objects.filter(source_key__startswith="salary:").exists())
        self.assertEqual(autopost.missing_count(), 0)


class ViewTests(Base):
    def test_payroll_pages_and_generate(self):
        self.client.login(username="admin1", password="pass12345")
        url = reverse("staff:payroll")
        self.assertContains(self.client.get(url, {"month": "2026-03"}), "No payslips for this month yet")
        r = self.client.post(reverse("staff:payroll_action", args=["generate"]), {"month": "2026-03"})
        self.assertEqual(r.status_code, 302)
        page = self.client.get(url, {"month": "2026-03"})
        self.assertContains(page, "Ali Raza")
        self.assertContains(page, "Sana Malik")
        self.assertEqual(page.context["net"], 104000)
        slip = self.slip()
        self.assertContains(self.client.get(reverse("staff:payslip", args=[slip.pk])), "Net pay")
        adjust = reverse("staff:payslip_action", args=[slip.pk, "adjust"])
        self.assertEqual(self.client.post(adjust, {"allowances": "5000", "other_deductions": "0", "note": "Eid"}).status_code, 302)
        self.assertEqual(self.slip().net_pay, 57000)
        bad = self.client.post(adjust, {"allowances": "abc"}, follow=True)
        self.assertContains(bad, "whole numbers")
        self.assertEqual(self.slip().net_pay, 57000)

    def test_roles(self):
        self.generate()
        slip = self.slip()
        approve = reverse("staff:payslip_action", args=[slip.pk, "approve"])
        pay = reverse("staff:payslip_action", args=[slip.pk, "pay"])
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.get(reverse("staff:payroll"), {"month": "2026-03"}).status_code, 200)
        self.assertEqual(self.client.post(approve).status_code, 403)                          # only the admin approves
        self.assertEqual(self.client.post(reverse("staff:payroll_action", args=["approve_all"]), {"month": "2026-03"}).status_code, 403)
        self.client.login(username="admin1", password="pass12345")
        self.assertEqual(self.client.post(approve).status_code, 302)
        self.assertEqual(self.slip().status, "approved")
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.post(pay, {"method": "cash"}).status_code, 302)          # the accountant pays
        self.assertEqual(self.slip().status, "paid")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("staff:payroll")).status_code, 403)

    def test_payslip_pdf(self):
        self.generate()
        self.mark(d(2), "absent")
        self.generate()
        slip = self.slip()
        payroll.approve_payslip(slip, self.admin)
        payroll.pay_payslip(slip, self.admin, "bank", "TX-1")
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("staff:payslip_pdf", args=[slip.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))


class ReportTests(Base):
    def test_payroll_sheet_report(self):
        self.generate()
        data = builders.hr_payroll(MAR, date(2026, 3, 31))
        self.assertEqual(data["rows"][0], ["Mar 2026", "Ali Raza", "Operations", 52000, 26, 0, 0, 0, 52000, 0, 0, 0, 52000, "Draft"])
        self.assertEqual(data["rows"][1][1], "Sana Malik")
        self.assertEqual(data["footer"], ["TOTAL", "", "", 104000, 52, 0, 0, 0, 104000, 0, 0, 0, 104000, ""])
        self.client.login(username="admin1", password="pass12345")
        self.assertEqual(self.client.get(reverse("reports:report", args=["hr_payroll"])).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:export", args=["hr_payroll"])).status_code, 200)
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("reports:report", args=["hr_payroll"])).status_code, 403)