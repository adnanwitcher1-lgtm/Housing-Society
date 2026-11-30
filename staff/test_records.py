from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from reports import builders
from staff import payroll, records, services
from staff.models import Department, Designation, Employee, EmployeeRecord, Payslip

User = get_user_model()
JOIN = date(2026, 1, 5)
MAR = date(2026, 3, 1)


def d(day):
    return date(2026, 3, day)


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.acc = User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.ops = Department.objects.create(name="Operations")
        self.sec = Department.objects.create(name="Security")
        self.supervisor = Designation.objects.create(department=self.ops, name="Supervisor")
        self.lead = Designation.objects.create(department=self.ops, name="Team Lead")
        self.guard_post = Designation.objects.create(department=self.sec, name="Guard")
        self.ali = self.employee("Ali Raza", "33100-1111111-1")
        self.sana = self.employee("Sana Malik", "33100-2222222-2")

    def employee(self, name, cnic, join=JOIN, basic=52000, **kw):
        return Employee.objects.create(full_name=name, cnic=cnic, phone="0300-1234567", department=self.ops,
                                       designation=self.supervisor, join_date=join, basic_salary=basic, **kw)

    def review(self, rating, day, employee=None, title="Review"):
        return records.add_record(employee or self.ali, self.admin, kind="review", title=title, rating=rating, day=day)

    def login(self, name):
        self.client.login(username=name, password="pass12345")


class ServiceTests(Base):
    def test_add_record_rules(self):
        with self.assertRaisesMessage(ValidationError, "rating from 1 to 5"):
            records.add_record(self.ali, self.admin, kind="review", title="Q1")
        with self.assertRaisesMessage(ValidationError, "rating from 1 to 5"):
            records.add_record(self.ali, self.admin, kind="review", title="Q1", rating=6)
        with self.assertRaisesMessage(ValidationError, "Only a performance review"):
            records.add_record(self.ali, self.admin, kind="award", title="Best", rating=5)
        with self.assertRaisesMessage(ValidationError, "future"):
            records.add_record(self.ali, self.admin, kind="note", title="x", day=self.today + timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "before the joining date"):
            records.add_record(self.ali, self.admin, kind="note", title="x", day=JOIN - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "record type"):
            records.add_record(self.ali, self.admin, kind="joined", title="x")
        with self.assertRaisesMessage(ValidationError, "title"):
            records.add_record(self.ali, self.admin, kind="note", title="  ")
        self.assertEqual(EmployeeRecord.objects.count(), 0)
        note = records.add_record(self.ali, self.admin, kind="warning", title="Late three times", details="Verbal")
        self.assertEqual((note.kind, note.auto, note.created_by, note.date), ("warning", False, self.admin, self.today))

    def test_summary(self):
        self.review(4, d(10))
        self.review(5, d(20))
        records.add_record(self.ali, self.admin, kind="award", title="Employee of the month", day=d(12))
        records.add_record(self.ali, self.admin, kind="warning", title="Late", day=d(15))
        self.assertEqual(records.summary(self.ali), {"avg_rating": 4.5, "reviews": 2, "awards": 1, "warnings": 1})
        self.assertEqual(records.summary(self.sana), {"avg_rating": None, "reviews": 0, "awards": 0, "warnings": 0})

    def test_change_salary(self):
        rec = records.change_salary(self.ali, self.admin, 60000, d(5), "Annual increment")
        self.ali.refresh_from_db()
        self.assertEqual(self.ali.basic_salary, 60000)
        self.assertEqual((rec.kind, rec.auto, rec.date, rec.title), ("salary", True, d(5), "Salary increased"))
        self.assertIn("PKR 52,000 to PKR 60,000", rec.details)
        self.assertEqual(records.change_salary(self.ali, self.admin, 55000, d(6), "Correction").title, "Salary decreased")
        with self.assertRaisesMessage(ValidationError, "already the current"):
            records.change_salary(self.ali, self.admin, 55000, d(6), "x")
        with self.assertRaisesMessage(ValidationError, "more than zero"):
            records.change_salary(self.ali, self.admin, 0, d(6), "x")
        with self.assertRaisesMessage(ValidationError, "effective date"):
            records.change_salary(self.ali, self.admin, 70000, self.today + timedelta(days=1), "x")
        with self.assertRaisesMessage(ValidationError, "effective date"):
            records.change_salary(self.ali, self.admin, 70000, JOIN - timedelta(days=1), "x")
        with self.assertRaisesMessage(ValidationError, "reason"):
            records.change_salary(self.ali, self.admin, 70000, d(6), "  ")
        services.mark_left(self.sana, d(20))
        with self.assertRaisesMessage(ValidationError, "active employee"):
            records.change_salary(self.sana, self.admin, 70000, d(6), "x")

    def test_salary_change_reaches_draft_payslips_only(self):
        payroll.generate_payroll(MAR, self.admin)
        records.change_salary(self.ali, self.admin, 78000, d(5), "Promotion")
        payroll.generate_payroll(MAR, self.admin)
        self.assertEqual(Payslip.objects.get(employee=self.ali, period=MAR).earned, 78000)
        payroll.approve_payslip(Payslip.objects.get(employee=self.ali, period=MAR), self.admin)
        records.change_salary(self.ali, self.admin, 90000, d(6), "Again")
        payroll.generate_payroll(MAR, self.admin)
        self.assertEqual(Payslip.objects.get(employee=self.ali, period=MAR).earned, 78000)      # approved: untouched

    def test_change_designation(self):
        rec = records.change_designation(self.ali, self.admin, self.guard_post, "Moved to security")
        self.ali.refresh_from_db()
        self.assertEqual((self.ali.designation, self.ali.department), (self.guard_post, self.sec))
        self.assertEqual((rec.kind, rec.auto), ("promotion", True))
        self.assertIn("Supervisor (Operations) to Guard (Security)", rec.details)
        with self.assertRaisesMessage(ValidationError, "already has"):
            records.change_designation(self.ali, self.admin, self.guard_post)
        Designation.objects.filter(pk=self.lead.pk).update(is_active=False)
        self.lead.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "not active"):
            records.change_designation(self.ali, self.admin, self.lead)
        services.mark_left(self.sana, d(20))
        with self.assertRaisesMessage(ValidationError, "active employee"):
            records.change_designation(self.sana, self.admin, self.guard_post)

    def test_onboarding_record_is_created_once(self):
        first = records.onboard(self.ali, self.admin)
        self.assertEqual((first.kind, first.date, first.auto), ("joined", JOIN, True))
        self.assertIn("Supervisor, Operations", first.details)
        self.assertIsNone(records.onboard(self.ali, self.admin))
        self.assertEqual(self.ali.records.filter(kind="joined").count(), 1)

    def test_mark_left_writes_a_record(self):
        services.mark_left(self.ali, d(20), "Resigned")
        rec = self.ali.records.get(kind="left")
        self.assertEqual((rec.date, rec.title, rec.details, rec.auto), (d(20), "Left the society", "Resigned", True))

    def test_rating_constraint_in_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            EmployeeRecord.objects.create(employee=self.ali, kind="review", title="x", rating=6)


class ViewTests(Base):
    def employee_data(self, **changes):
        data = {"full_name": "Bilal Ahmed", "cnic": "33100-6666666-6", "phone": "0300-5551234", "email": "",
                "address": "", "date_of_birth": "", "emergency_name": "", "emergency_phone": "",
                "department": self.ops.pk, "designation": self.supervisor.pk, "join_date": JOIN.isoformat(),
                "basic_salary": "45000", "user": "", "notes": ""}
        data.update(changes)
        return data

    def test_new_employee_gets_a_joined_record(self):
        self.login("admin1")
        self.assertEqual(self.client.post(reverse("staff:employee_new"), self.employee_data()).status_code, 302)
        rec = EmployeeRecord.objects.get()
        self.assertEqual((rec.kind, rec.date, rec.employee.full_name), ("joined", JOIN, "Bilal Ahmed"))

    def test_editing_the_form_cannot_bypass_the_history(self):
        self.login("admin1")
        data = self.employee_data(full_name="Ali Raza", cnic=self.ali.cnic, basic_salary="60000", designation=self.lead.pk)
        self.assertEqual(self.client.post(reverse("staff:employee_edit", args=[self.ali.pk]), data).status_code, 302)
        self.assertEqual(self.ali.records.filter(kind="salary").count(), 1)
        self.assertEqual(self.ali.records.filter(kind="promotion").count(), 1)
        same = self.client.post(reverse("staff:employee_edit", args=[self.ali.pk]), {**data, "phone": "0300-9998887"})
        self.assertEqual(same.status_code, 302)
        self.assertEqual(self.ali.records.count(), 2)              # nothing changed in salary or designation

    def test_page_permissions(self):
        self.login("admin1")
        page = self.client.get(reverse("staff:records", args=[self.ali.pk]))
        self.assertContains(page, "No records yet")
        self.assertContains(page, "Change salary")
        self.login("acc")
        self.assertEqual(self.client.get(reverse("staff:records", args=[self.ali.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff:records_action", args=[self.ali.pk, "add"]), {}).status_code, 403)
        self.login("guard1")
        self.assertEqual(self.client.get(reverse("staff:records", args=[self.ali.pk])).status_code, 403)

    def test_detail_page_link_is_for_the_admin_only(self):
        link = reverse("staff:records", args=[self.ali.pk])
        self.login("admin1")
        self.assertContains(self.client.get(reverse("staff:employee", args=[self.ali.pk])), link)
        self.login("acc")
        self.assertNotContains(self.client.get(reverse("staff:employee", args=[self.ali.pk])), link)

    def test_add_record_view(self):
        self.login("admin1")
        url = reverse("staff:records_action", args=[self.ali.pk, "add"])
        data = {"kind": "review", "title": "Q1 review", "rating": "4", "period_label": "Q1 2026",
                "date": d(10).isoformat(), "details": "Reliable"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        rec = EmployeeRecord.objects.get()
        self.assertEqual((rec.rating, rec.period_label, rec.created_by), (4, "Q1 2026", self.admin))
        self.assertContains(self.client.get(reverse("staff:records", args=[self.ali.pk])), "Q1 review")
        bad = self.client.post(url, {**data, "rating": "9"}, follow=True)
        self.assertContains(bad, "rating from 1 to 5")
        worse = self.client.post(url, {**data, "rating": "four"}, follow=True)
        self.assertContains(worse, "whole number")
        self.assertEqual(EmployeeRecord.objects.count(), 1)
        only_awards = self.client.get(reverse("staff:records", args=[self.ali.pk]), {"kind": "award"})
        self.assertNotContains(only_awards, "Q1 review")

    def test_salary_and_designation_views(self):
        self.login("admin1")
        salary = reverse("staff:records_action", args=[self.ali.pk, "salary"])
        ok = self.client.post(salary, {"new_salary": "60000", "effective_date": d(5).isoformat(), "reason": "Annual increment"})
        self.assertEqual(ok.status_code, 302)
        self.ali.refresh_from_db()
        self.assertEqual(self.ali.basic_salary, 60000)
        self.assertContains(self.client.post(salary, {"new_salary": "60000", "effective_date": d(5).isoformat(),
                                                      "reason": "x"}, follow=True), "already the current")
        self.assertContains(self.client.post(salary, {"new_salary": "", "reason": "x"}, follow=True), "Enter the new salary")
        designation = reverse("staff:records_action", args=[self.ali.pk, "designation"])
        self.assertEqual(self.client.post(designation, {"designation": self.lead.pk, "reason": "Promoted"}).status_code, 302)
        self.ali.refresh_from_db()
        self.assertEqual(self.ali.designation, self.lead)
        self.assertContains(self.client.post(designation, {}, follow=True), "Choose the new designation")


class ReportTests(Base):
    def test_performance_report(self):
        for offset, status in enumerate(["present", "present", "late", "half_day", "absent"]):
            services.save_sheet(d(2 + offset), {self.ali.pk: (status, "")}, self.admin)
        self.review(4, d(10))
        self.review(5, d(20))
        records.add_record(self.ali, self.admin, kind="award", title="Best", day=d(12))
        records.add_record(self.ali, self.admin, kind="warning", title="Late", day=d(15))
        self.review(3, date(2026, 2, 10), title="Outside the period")
        data = builders.hr_performance(MAR, date(2026, 3, 31))
        self.assertEqual(data["rows"][0], [self.ali.code, "Ali Raza", "Operations", 70, 1, 1, 2, 4.5, 1, 1])
        self.assertEqual(data["rows"][1], [self.sana.code, "Sana Malik", "Operations", 0, 0, 0, 0, "", 0, 0])
        self.assertEqual(data["footer"], ["TOTAL", "", "", "", 1, 1, 2, "", 1, 1])
        self.login("admin1")
        self.assertEqual(self.client.get(reverse("reports:report", args=["hr_performance"])).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:export", args=["hr_performance"])).status_code, 200)
        self.login("acc")
        self.assertEqual(self.client.get(reverse("reports:report", args=["hr_performance"])).status_code, 403)