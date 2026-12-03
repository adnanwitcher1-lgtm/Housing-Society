import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit import services as audit
from audit.models import AuditEvent
from finance import services as finance
from sales.models import Customer
from society.models import Society
from staff import payroll, records
from staff.models import Department, Designation, Employee

User = get_user_model()
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"


def fake_request(user=None, ip="10.0.0.5"):
    request = RequestFactory().get("/", REMOTE_ADDR=ip, HTTP_USER_AGENT="TestBrowser/1.0")
    request.user = user or AnonymousUser()
    return request


class Base(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.acc = User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")

    def login(self, name):
        self.client.login(username=name, password="pass12345")

    def as_user(self, user, ip="10.0.0.5"):
        token = audit.set_request(fake_request(user, ip))
        self.addCleanup(audit.reset_request, token)

    def events(self, action, object_type):
        return AuditEvent.objects.filter(action=action, object_type=object_type).order_by("id")


class AuthEventTests(Base):
    def test_login_failed_login_and_logout_are_logged(self):
        self.client.login(username="admin1", password="pass12345")
        self.client.login(username="admin1", password="wrong-password-123")
        self.client.logout()
        events = list(AuditEvent.objects.filter(action__in=["login", "login_failed", "logout"]).order_by("id"))
        self.assertEqual([e.action for e in events], ["login", "login_failed", "logout"])
        self.assertEqual((events[0].user, events[0].role), (self.admin, "society_admin"))
        self.assertEqual((events[1].user, events[1].username), (None, "admin1"))
        self.assertEqual(events[2].user, self.admin)
        self.assertNotIn("wrong-password-123", str(list(AuditEvent.objects.values())))


class ModelChangeTests(Base):
    def setUp(self):
        super().setUp()
        self.as_user(self.admin)

    def test_create_update_and_delete(self):
        c = Customer.objects.create(full_name="Ali Khan", phone="0300-1", cnic="33100-1234567-1")
        created = self.events("create", "sales.Customer").get()
        self.assertEqual((created.user, created.username, created.role, created.ip),
                         (self.admin, "admin1", "society_admin", "10.0.0.5"))
        self.assertEqual((created.object_id, created.object_repr, created.details, created.user_agent),
                         (str(c.pk), "Ali Khan (*****-*******-*)", "Created", "TestBrowser/1.0"))
        c.phone = "0300-2"
        c.save()
        update = self.events("update", "sales.Customer").get()
        self.assertIn("phone: 0300-1 -> 0300-2", update.details)
        self.assertNotIn("cnic", update.details)
        before = AuditEvent.objects.count()
        c.save()                                                    # nothing changed: no event
        self.assertEqual(AuditEvent.objects.count(), before)
        c.cnic = "33100-7654321-9"
        c.save()
        masked = self.events("update", "sales.Customer").last()
        self.assertEqual(masked.details, "cnic changed")
        self.assertNotIn("7654321", str(list(AuditEvent.objects.values())))
        pk = c.pk
        c.delete()
        self.assertEqual(self.events("delete", "sales.Customer").get().object_id, str(pk))

    def test_user_password_and_role_changes(self):
        guard = User.objects.get(username="guard1")
        guard.set_password("new-secret-123")
        guard.save()
        guard.role = "accountant"
        guard.save()
        changes = [e.details for e in self.events("update", "accounts.User")]
        self.assertEqual(changes, ["password changed", "role: security_guard -> accountant"])
        self.assertNotIn("new-secret-123", str(list(AuditEvent.objects.values())))
        self.assertNotIn("pbkdf2", str(list(AuditEvent.objects.values())))
        before = AuditEvent.objects.count()
        guard.last_login = timezone.now()
        guard.save(update_fields=["last_login"])                     # logging in must not flood the log
        self.assertEqual(AuditEvent.objects.count(), before)

    def test_untracked_models_are_not_logged(self):
        before = AuditEvent.objects.count()
        from django.contrib.auth.models import Group
        Group.objects.create(name="Operations")
        self.assertEqual(AuditEvent.objects.count(), before)

    def test_a_salary_change_shows_old_and_new_values(self):
        dept = Department.objects.create(name="Operations")
        post = Designation.objects.create(department=dept, name="Supervisor")
        employee = Employee.objects.create(full_name="Ali Raza", cnic="33100-1111111-1", phone="0300-1234567",
                                           department=dept, designation=post, join_date=date(2026, 1, 5), basic_salary=52000)
        records.change_salary(employee, self.admin, 60000, date(2026, 3, 5), "Annual increment")
        update = self.events("update", "staff.Employee").get()
        self.assertIn("basic_salary: 52000 -> 60000", update.details)
        self.assertEqual(update.username, "admin1")


class RequestAttributionTests(Base):
    def test_a_real_request_is_attributed_to_the_user_and_ip(self):
        finance.ensure_chart()
        from finance.models import Account

        self.login("admin1")
        r = self.client.post(reverse("finance:voucher_new"), {
            "kind": "payment", "date": timezone.localdate().isoformat(), "amount": "2500",
            "account": Account.objects.get(code="5002").pk, "money_account": Account.objects.get(code="1001").pk,
            "memo": "Street light bill", "party": "LESCO", "reference": "INV-1"})
        self.assertEqual(r.status_code, 302)
        event = self.events("create", "finance.JournalEntry").get()
        self.assertEqual((event.username, event.ip), ("admin1", "127.0.0.1"))


class FileAccessTests(Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        override = override_settings(MEDIA_ROOT=folder)
        override.enable()
        self.addCleanup(override.disable)

    def test_customer_files_are_logged(self):
        customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1", cnic="33100-1234567-1",
                                           cnic_document=SimpleUploadedFile("scan.pdf", PDF))
        self.login("admin1")
        r = self.client.get(reverse("documents:customer_file", args=[customer.pk, "cnic"]))
        r.close()
        event = self.events("view_file", "sales.Customer").get()
        self.assertEqual((event.username, event.object_id, event.details), ("admin1", str(customer.pk), "Opened the CNIC document"))
        self.client.get(reverse("documents:customer_file", args=[customer.pk, "photo"]))          # no photo: 404, not logged
        self.assertEqual(self.events("view_file", "sales.Customer").count(), 1)

    def test_legal_document_downloads_are_logged(self):
        from documents.models import SocietyDocument

        doc = SocietyDocument.objects.create(title="Registration", category="registration",
                                             file=SimpleUploadedFile("r.pdf", PDF), original_name="r.pdf")
        self.login("admin1")
        self.client.get(reverse("documents:legal_download", args=[doc.pk])).close()
        event = self.events("download", "documents.SocietyDocument").get()
        self.assertEqual((event.username, event.object_repr), ("admin1", "Registration"))

    def test_report_exports_are_logged(self):
        Society.objects.create(name="Green Valley")
        self.login("admin1")
        self.assertEqual(self.client.get(reverse("reports:export", args=["plots"])).status_code, 200)
        event = AuditEvent.objects.get(action="export")
        self.assertEqual(event.username, "admin1")
        self.assertIn("Plot availability", event.details)

    def test_payslip_downloads_are_logged(self):
        dept = Department.objects.create(name="Operations")
        post = Designation.objects.create(department=dept, name="Supervisor")
        Employee.objects.create(full_name="Ali Raza", cnic="33100-1111111-1", phone="0300-1234567", department=dept,
                                designation=post, join_date=date(2026, 1, 5), basic_salary=52000)
        payroll.generate_payroll(date(2026, 3, 1), self.admin)
        slip = Employee.objects.get().payslips.get()
        self.login("admin1")
        self.assertEqual(self.client.get(reverse("staff:payslip_pdf", args=[slip.pk])).status_code, 200)
        event = self.events("download", "staff.Payslip").get()
        self.assertEqual((event.username, event.object_id), ("admin1", str(slip.pk)))


class IntegrityTests(Base):
    def test_events_cannot_be_changed_or_deleted(self):
        event = AuditEvent.objects.create(action="login", username="x")
        event.details = "tampered"
        with self.assertRaises(PermissionError):
            event.save()
        with self.assertRaises(PermissionError):
            event.delete()
        self.assertEqual(AuditEvent.objects.get(pk=event.pk).details, "")

    def test_a_failing_audit_never_breaks_the_real_action(self):
        with mock.patch("audit.services.AuditEvent") as model:
            model.objects.create.side_effect = RuntimeError("db down")
            with self.assertLogs("audit.services", level="ERROR"):
                customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1", cnic="33100-1234567-1")
        self.assertTrue(Customer.objects.filter(pk=customer.pk).exists())

    def test_client_ip_ignores_forwarded_headers_unless_trusted(self):
        request = RequestFactory().get("/", REMOTE_ADDR="10.1.1.1", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1")
        self.assertEqual(audit.client_ip(request), "10.1.1.1")
        with override_settings(AUDIT_TRUST_PROXY=True):
            self.assertEqual(audit.client_ip(request), "203.0.113.9")


class PageAndReportTests(Base):
    def setUp(self):
        super().setUp()
        AuditEvent.objects.create(action="login", username="ali", details="from home")
        AuditEvent.objects.create(action="export", username="sara", object_type="reports", details="Plot availability report")

    def test_page_filters_and_permissions(self):
        url = reverse("audit:log")
        self.login("admin1")
        both = self.client.get(url)
        self.assertContains(both, "from home")
        self.assertContains(both, "Plot availability report")
        only_export = self.client.get(url, {"action": "export"})
        self.assertContains(only_export, "Plot availability report")
        self.assertNotContains(only_export, "from home")
        self.assertContains(self.client.get(url, {"user": "ali"}), "from home")
        self.assertNotContains(self.client.get(url, {"user": "ali"}), "Plot availability report")
        self.assertContains(self.client.get(url, {"q": "availability"}), "Plot availability report")
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.assertNotContains(self.client.get(url, {"from": tomorrow}), "from home")
        for name in ("acc", "guard1"):
            self.login(name)
            self.assertEqual(self.client.get(url).status_code, 403, name)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_audit_report(self):
        from reports import builders

        today = timezone.localdate()
        data = builders.audit_log(today, today)
        self.assertTrue(any(row[1] == "sara" and row[3] == "Exported a report" for row in data["rows"]))
        self.assertEqual(data["footer"][0], f"{len(data['rows'])} events")
        self.login("admin1")
        self.assertEqual(self.client.get(reverse("reports:report", args=["audit_log"])).status_code, 200)
        before = AuditEvent.objects.filter(action="export").count()
        self.assertEqual(self.client.get(reverse("reports:export", args=["audit_log"])).status_code, 200)
        self.assertEqual(AuditEvent.objects.filter(action="export").count(), before + 1)
        self.login("acc")
        self.assertEqual(self.client.get(reverse("reports:report", args=["audit_log"])).status_code, 403)