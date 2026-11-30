from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from reports import builders
from staff import services
from staff.models import Attendance, Department, Designation, Employee, LeaveRequest

User = get_user_model()
MON = date(2026, 3, 2)          # a Monday; the Sunday (weekly off) is MON + 6
JOIN = date(2026, 1, 5)


def days(n):
    return timedelta(days=n)


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.future_monday = self.today - days(self.today.weekday()) + days(14)       # always after today
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.acc = User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.ops = Department.objects.create(name="Operations")
        self.sec = Department.objects.create(name="Security")
        self.supervisor = Designation.objects.create(department=self.ops, name="Supervisor")
        self.guard_post = Designation.objects.create(department=self.sec, name="Guard")
        self.ali = self.employee("Ali Raza", "33100-1111111-1")
        self.sana = self.employee("Sana Malik", "33100-2222222-2", dept=self.sec, desig=self.guard_post)

    def employee(self, name, cnic, dept=None, desig=None, join=JOIN, **kw):
        return Employee.objects.create(full_name=name, cnic=cnic, phone="0300-1234567", department=dept or self.ops,
                                       designation=desig or self.supervisor, join_date=join, basic_salary=50000, **kw)

    def req(self, employee=None, **kw):
        data = {"kind": "annual", "start_date": MON, "end_date": MON + days(2), "reason": "Family", "user": self.admin}
        data.update(kw)
        return services.request_leave(employee or self.ali, **data)

    def sheet(self, day, employee, status, note=""):
        return services.save_sheet(day, {employee.pk: (status, note)}, self.admin)


class OrgTests(Base):
    def test_department_and_designation_rules(self):
        with self.assertRaisesMessage(ValidationError, "already exists"):
            services.create_department("operations")
        with self.assertRaises(ValidationError):
            services.create_department("  ")
        with self.assertRaisesMessage(ValidationError, "already exists"):
            services.create_designation(self.ops, "supervisor")
        other = services.create_designation(self.sec, "Supervisor")       # the same name in another department is fine
        self.assertEqual(other.department, self.sec)

    def test_cannot_deactivate_while_employees_are_active(self):
        with self.assertRaisesMessage(ValidationError, "active employees"):
            services.set_org_active(self.ops, False)
        with self.assertRaisesMessage(ValidationError, "active employees"):
            services.set_org_active(self.supervisor, False)
        empty = services.create_department("Archive")
        services.set_org_active(empty, False)
        self.assertFalse(empty.is_active)
        services.set_org_active(empty, True)
        self.assertTrue(empty.is_active)


class EmployeeTests(Base):
    def build(self, **kw):
        data = dict(full_name="New Person", cnic="33100-3333333-3", phone="0300-7654321", department=self.ops,
                    designation=self.supervisor, join_date=JOIN, basic_salary=40000)
        data.update(kw)
        return Employee(**data)

    def errors(self, employee):
        with self.assertRaises(ValidationError) as ctx:
            employee.full_clean()
        return ctx.exception.message_dict

    def test_valid_employee_passes(self):
        self.build(date_of_birth=JOIN - days(30 * 365)).full_clean()

    def test_designation_must_belong_to_the_department(self):
        self.assertIn("designation", self.errors(self.build(designation=self.guard_post)))

    def test_date_and_salary_rules(self):
        self.assertIn("join_date", self.errors(self.build(join_date=self.today + days(1))))
        self.assertIn("date_of_birth", self.errors(self.build(date_of_birth=JOIN - days(10 * 365))))
        self.assertIn("basic_salary", self.errors(self.build(basic_salary=-1)))

    def test_cnic_must_be_unique_and_well_formed(self):
        self.assertIn("cnic", self.errors(self.build(cnic=self.ali.cnic)))
        self.assertIn("cnic", self.errors(self.build(cnic="123")))

    def test_employee_code(self):
        self.assertEqual(self.ali.code, f"EMP-{self.ali.pk:04d}")


class MarkLeftTests(Base):
    def test_mark_left_closes_everything_that_depends_on_the_employee(self):
        login = User.objects.create_user("sana_login", password="pass12345", role="security_guard")
        self.sana.user = login
        self.sana.save()
        pending = self.req(self.sana, kind="casual", start_date=self.future_monday, end_date=self.future_monday)
        approved = self.req(self.sana, kind="casual", start_date=self.future_monday + days(7),
                            end_date=self.future_monday + days(7))
        services.decide_leave(approved, self.admin, True)
        self.assertEqual(Attendance.objects.filter(employee=self.sana, status="leave").count(), 1)
        left = services.mark_left(self.sana, MON + days(14), "Resigned")
        self.assertEqual((left.status, left.leave_date), ("left", MON + days(14)))
        self.assertIn("Resigned", left.notes)
        login.refresh_from_db()
        self.assertFalse(login.is_active)
        pending.refresh_from_db()
        approved.refresh_from_db()
        self.assertEqual((pending.status, approved.status), ("cancelled", "cancelled"))
        self.assertEqual(Attendance.objects.filter(employee=self.sana).count(), 0)

    def test_mark_left_rules(self):
        with self.assertRaisesMessage(ValidationError, "before the joining date"):
            services.mark_left(self.ali, JOIN - days(1))
        with self.assertRaisesMessage(ValidationError, "future"):
            services.mark_left(self.ali, self.today + days(1))
        services.mark_left(self.ali, MON)
        with self.assertRaisesMessage(ValidationError, "already left"):
            services.mark_left(self.ali, MON)


class AttendanceTests(Base):
    def test_sheet_lists_only_people_employed_that_day(self):
        self.employee("Late Joiner", "33100-4444444-4", join=MON + days(2))
        gone = self.employee("Gone Early", "33100-5555555-5")
        services.mark_left(gone, MON - days(1))

        def names(day):
            return sorted(e.full_name for e in services.sheet_employees(day))

        self.assertEqual(names(MON), ["Ali Raza", "Sana Malik"])
        self.assertIn("Late Joiner", names(MON + days(3)))
        self.assertNotIn("Gone Early", names(MON))

    def test_save_sheet_creates_and_updates(self):
        saved = services.save_sheet(MON, {self.ali.pk: ("present", ""), self.sana.pk: ("absent", "No call")}, self.admin)
        self.assertEqual(saved, 2)
        row = Attendance.objects.get(employee=self.sana, date=MON)
        self.assertEqual((row.status, row.note, row.marked_by), ("absent", "No call", self.admin))
        services.save_sheet(MON, {self.sana.pk: ("late", ""), self.ali.pk: ("", "")}, self.admin)   # blank keeps the record
        self.assertEqual(Attendance.objects.get(employee=self.sana, date=MON).status, "late")
        self.assertEqual(Attendance.objects.get(employee=self.ali, date=MON).status, "present")
        self.assertEqual(Attendance.objects.filter(date=MON).count(), 2)

    def test_sheet_rules(self):
        with self.assertRaisesMessage(ValidationError, "future"):
            self.sheet(self.today + days(1), self.ali, "present")
        with self.assertRaisesMessage(ValidationError, "Unknown"):
            self.sheet(MON, self.ali, "holiday")
        with self.assertRaisesMessage(ValidationError, "leave request"):
            self.sheet(MON, self.ali, "leave")
        late = self.employee("Late Joiner", "33100-4444444-4", join=MON + days(2))
        self.assertEqual(self.sheet(MON, late, "present"), 0)          # not employed yet: ignored
        self.assertFalse(Attendance.objects.exists())

    def test_leave_rows_are_locked(self):
        services.decide_leave(self.req(start_date=MON, end_date=MON), self.admin, True)
        with self.assertRaisesMessage(ValidationError, "approved leave"):
            self.sheet(MON, self.ali, "present")
        self.assertEqual(Attendance.objects.get(employee=self.ali, date=MON).status, "leave")

    def test_attendance_summary(self):
        for offset, status in enumerate(["present", "present", "late", "half_day", "absent"]):
            self.sheet(MON + days(offset), self.ali, status)
        summary = services.attendance_summary(MON, MON + days(6))
        self.assertEqual(summary[self.ali.pk], {"present": 2, "late": 1, "half_day": 1, "absent": 1})
        self.assertNotIn(self.sana.pk, summary)


class LeaveTests(Base):
    def test_working_days_skip_the_weekly_off(self):
        found = services.working_days(MON, MON + days(7))
        self.assertEqual(len(found), 7)
        self.assertNotIn(MON + days(6), found)
        with self.settings(STAFF_WEEKLY_OFF=(5, 6)):
            self.assertEqual(len(services.working_days(MON, MON + days(6))), 5)

    def test_request_rules(self):
        with self.assertRaisesMessage(ValidationError, "end date"):
            self.req(start_date=MON + days(2), end_date=MON)
        with self.assertRaisesMessage(ValidationError, "90 days"):
            self.req(end_date=MON + days(91))
        with self.assertRaisesMessage(ValidationError, "joining date"):
            self.req(start_date=JOIN - days(3), end_date=JOIN - days(3))
        with self.assertRaisesMessage(ValidationError, "no working days"):
            self.req(start_date=MON + days(6), end_date=MON + days(6))
        with self.assertRaisesMessage(ValidationError, "kind of leave"):
            self.req(kind="vacation")
        first = self.req()
        with self.assertRaisesMessage(ValidationError, "already has leave"):
            self.req(start_date=MON + days(2), end_date=MON + days(4))
        services.decide_leave(first, self.admin, False)                # a rejected request no longer blocks the dates
        self.assertEqual(self.req().days, 3)
        services.mark_left(self.sana, MON)
        with self.assertRaisesMessage(ValidationError, "active employee"):
            self.req(self.sana)

    def test_approval_marks_attendance_on_working_days(self):
        leave = self.req(start_date=MON + days(4), end_date=MON + days(7))      # Fri, Sat, Sun, Mon
        self.assertEqual(leave.days, 3)
        decided = services.decide_leave(leave, self.admin, True, "OK")
        marked = sorted(Attendance.objects.filter(employee=self.ali, status="leave").values_list("date", flat=True))
        self.assertEqual(marked, [MON + days(4), MON + days(5), MON + days(7)])
        self.assertEqual((decided.status, decided.decided_by, decided.decision_note), ("approved", self.admin, "OK"))

    @override_settings(LEAVE_ALLOWANCE={"annual": 2})
    def test_approval_respects_the_yearly_allowance(self):
        services.decide_leave(self.req(start_date=MON, end_date=MON + days(1)), self.admin, True)
        second = self.req(start_date=MON + days(2), end_date=MON + days(2))
        with self.assertRaisesMessage(ValidationError, "0 day(s)"):
            services.decide_leave(second, self.admin, True)
        second.refresh_from_db()
        self.assertEqual(second.status, "pending")
        unpaid = self.req(kind="unpaid", start_date=MON + days(3), end_date=MON + days(4))
        self.assertEqual(services.decide_leave(unpaid, self.admin, True).status, "approved")

    def test_approval_is_refused_over_marked_attendance_but_an_absence_is_excused(self):
        self.sheet(MON, self.ali, "present")
        leave = self.req(start_date=MON, end_date=MON)
        with self.assertRaisesMessage(ValidationError, "already marked"):
            services.decide_leave(leave, self.admin, True)
        self.sheet(MON, self.ali, "absent")
        services.decide_leave(leave, self.admin, True)
        self.assertEqual(Attendance.objects.get(employee=self.ali, date=MON).status, "leave")

    def test_reject_and_double_decision(self):
        leave = self.req()
        rejected = services.decide_leave(leave, self.admin, False, "Busy period")
        self.assertEqual((rejected.status, rejected.decision_note), ("rejected", "Busy period"))
        self.assertFalse(Attendance.objects.exists())
        with self.assertRaisesMessage(ValidationError, "already been decided"):
            services.decide_leave(leave, self.admin, True)

    def test_cancel_leave(self):
        pending = self.req()
        services.cancel_leave(pending)
        pending.refresh_from_db()
        self.assertEqual(pending.status, "cancelled")
        with self.assertRaisesMessage(ValidationError, "Only a pending"):
            services.cancel_leave(pending)
        upcoming = self.req(start_date=self.future_monday, end_date=self.future_monday + days(1))
        services.decide_leave(upcoming, self.admin, True)
        self.assertEqual(Attendance.objects.filter(employee=self.ali, status="leave").count(), 2)
        services.cancel_leave(upcoming)
        self.assertEqual(Attendance.objects.filter(employee=self.ali).count(), 0)
        started = self.req(start_date=MON, end_date=MON)
        services.decide_leave(started, self.admin, True)
        with self.assertRaisesMessage(ValidationError, "already started"):
            services.cancel_leave(started)

    def test_leave_balance(self):
        services.decide_leave(self.req(start_date=MON, end_date=MON + days(2)), self.admin, True)
        rows = {r["kind"]: r for r in services.leave_balance(self.ali, MON.year)}
        self.assertEqual((rows["annual"]["allowance"], rows["annual"]["used"], rows["annual"]["remaining"]), (14, 3, 11))
        self.assertEqual((rows["unpaid"]["allowance"], rows["unpaid"]["remaining"]), (None, None))


class ViewTests(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="admin1", password="pass12345")

    def employee_data(self, **changes):
        data = {"full_name": "Bilal Ahmed", "cnic": "33100-6666666-6", "phone": "0300-5551234", "email": "",
                "address": "Block A", "date_of_birth": "1995-04-12", "emergency_name": "Father",
                "emergency_phone": "0300-1112223", "department": self.ops.pk, "designation": self.supervisor.pk,
                "join_date": JOIN.isoformat(), "basic_salary": "45000", "user": "", "notes": ""}
        data.update(changes)
        return data

    def test_employee_list_filters_and_stats(self):
        self.sheet(self.today, self.ali, "present")
        r = self.client.get(reverse("staff:employees"))
        self.assertContains(r, "Ali Raza")
        self.assertContains(r, "Sana Malik")
        self.assertEqual((r.context["active_count"], r.context["present_today"]), (2, 1))
        only_security = self.client.get(reverse("staff:employees"), {"department": self.sec.pk})
        self.assertContains(only_security, "Sana Malik")
        self.assertNotContains(only_security, "Ali Raza")
        self.assertContains(self.client.get(reverse("staff:employees"), {"q": "ali"}), "Ali Raza")
        self.assertNotContains(self.client.get(reverse("staff:employees"), {"status": "left"}), "Ali Raza")

    def test_create_and_edit_employee(self):
        r = self.client.post(reverse("staff:employee_new"), self.employee_data())
        self.assertEqual(r.status_code, 302)
        bilal = Employee.objects.get(cnic="33100-6666666-6")
        self.assertEqual((bilal.full_name, bilal.basic_salary), ("Bilal Ahmed", 45000))
        wrong = self.client.post(reverse("staff:employee_new"),
                                 self.employee_data(cnic="33100-7777777-7", designation=self.guard_post.pk))
        self.assertContains(wrong, "belongs to another department")
        self.assertFalse(Employee.objects.filter(cnic="33100-7777777-7").exists())
        edit = self.client.post(reverse("staff:employee_edit", args=[bilal.pk]), self.employee_data(phone="0300-9998887"))
        self.assertEqual(edit.status_code, 302)
        bilal.refresh_from_db()
        self.assertEqual(bilal.phone, "0300-9998887")

    def test_detail_page_and_mark_left(self):
        r = self.client.get(reverse("staff:employee", args=[self.ali.pk]))
        self.assertContains(r, "Leave balance")
        self.assertContains(r, "Ali Raza")
        done = self.client.post(reverse("staff:employee_left", args=[self.ali.pk]),
                                {"leave_date": self.today.isoformat(), "reason": "Resigned"})
        self.assertEqual(done.status_code, 302)
        self.ali.refresh_from_db()
        self.assertEqual(self.ali.status, "left")
        again = self.client.post(reverse("staff:employee_left", args=[self.ali.pk]),
                                 {"leave_date": self.today.isoformat()}, follow=True)
        self.assertContains(again, "already left")

    def test_departments_page_actions(self):
        self.assertContains(self.client.get(reverse("staff:org")), "Operations")
        self.client.post(reverse("staff:org_department_add"), {"name": "Admin"})
        admin_dept = Department.objects.get(name="Admin")
        self.client.post(reverse("staff:org_designation_add"), {"department": admin_dept.pk, "name": "Clerk"})
        self.assertTrue(Designation.objects.filter(department=admin_dept, name="Clerk").exists())
        dup = self.client.post(reverse("staff:org_department_add"), {"name": "admin"}, follow=True)
        self.assertContains(dup, "already exists")
        blocked = self.client.post(reverse("staff:org_toggle", args=["department", self.ops.pk]), follow=True)
        self.assertContains(blocked, "active employees")
        self.client.post(reverse("staff:org_toggle", args=["department", admin_dept.pk]))
        admin_dept.refresh_from_db()
        self.assertFalse(admin_dept.is_active)

    def test_attendance_sheet_page(self):
        page = self.client.get(reverse("staff:attendance"), {"date": MON.isoformat()})
        self.assertContains(page, "Ali Raza")
        r = self.client.post(reverse("staff:attendance"), {
            "date": MON.isoformat(), f"status_{self.ali.pk}": "present", f"note_{self.ali.pk}": "",
            f"status_{self.sana.pk}": "absent", f"note_{self.sana.pk}": "No call"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Attendance.objects.get(employee=self.sana, date=MON).note, "No call")
        self.assertEqual(Attendance.objects.filter(date=MON).count(), 2)

    def test_leave_pages_flow(self):
        data = {"employee": self.ali.pk, "kind": "annual", "start_date": MON.isoformat(),
                "end_date": (MON + days(2)).isoformat(), "reason": "Family"}
        self.assertEqual(self.client.post(reverse("staff:leave_new"), data).status_code, 302)
        leave = LeaveRequest.objects.get()
        self.assertContains(self.client.get(reverse("staff:leave_list")), "Ali Raza")
        self.assertContains(self.client.post(reverse("staff:leave_new"), data), "already has leave")
        self.client.post(reverse("staff:leave_action", args=[leave.pk, "approve"]), {"note": "OK"})
        leave.refresh_from_db()
        self.assertEqual(leave.status, "approved")
        later = self.req(start_date=MON + days(7), end_date=MON + days(7))
        self.client.post(reverse("staff:leave_action", args=[later.pk, "reject"]), {"note": "No"})
        later.refresh_from_db()
        self.assertEqual(later.status, "rejected")

    def test_permissions(self):
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("staff:employees")).status_code, 403)
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.get(reverse("staff:employees")).status_code, 200)
        self.assertEqual(self.client.get(reverse("staff:attendance")).status_code, 200)
        self.assertEqual(self.client.post(reverse("staff:employee_new"), self.employee_data()).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff:attendance"), {"date": MON.isoformat()}).status_code, 403)
        self.assertEqual(self.client.get(reverse("staff:leave_new")).status_code, 403)
        leave = self.req()
        self.assertEqual(self.client.post(reverse("staff:leave_action", args=[leave.pk, "approve"])).status_code, 403)


class ReportTests(Base):
    def test_attendance_summary_and_directory(self):
        for offset, status in enumerate(["present", "present", "late", "half_day", "absent"]):
            self.sheet(MON + days(offset), self.ali, status)
        data = builders.hr_attendance(MON, MON + days(6))
        self.assertEqual(data["rows"][0], [self.ali.code, "Ali Raza", "Operations", 2, 1, 1, 1, 0, 70])
        self.assertEqual(data["rows"][1], [self.sana.code, "Sana Malik", "Security", 0, 0, 0, 0, 0, 0])
        self.assertEqual(data["footer"], ["TOTAL", "", "", 2, 1, 1, 1, 0, 70])
        directory = builders.hr_employees(None, None)
        self.assertEqual(directory["rows"][0], [self.ali.code, "Ali Raza", "33100-1111111-1", "0300-1234567",
                                                "Operations", "Supervisor", "05-Jan-2026", 50000])
        self.assertEqual(directory["footer"][7], 100000)

    def test_report_pages_and_permissions(self):
        self.client.login(username="admin1", password="pass12345")
        for key in ("hr_attendance", "hr_employees"):
            self.assertEqual(self.client.get(reverse("reports:report", args=[key])).status_code, 200, key)
            self.assertEqual(self.client.get(reverse("reports:export", args=[key])).status_code, 200, key)
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("reports:report", args=["hr_attendance"])).status_code, 403)