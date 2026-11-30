import io
import os
import re
import shutil
import tempfile
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from documents.models import SocietyDocument
from notifications.models import Notification
from sales.models import Customer
from sales.uploads import validate_customer_file, validate_photo, validate_society_file

User = get_user_model()
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
JPG = b"\xff\xd8\xff\xe0" + b"0" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class MediaMixin:
    """Keep every uploaded test file in a throw-away folder."""

    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        override = override_settings(MEDIA_ROOT=folder)
        override.enable()
        self.addCleanup(override.disable)

    def login(self, name):
        self.client.login(username=name, password="pass12345")


class ValidatorTests(TestCase):
    def test_accepts_real_files(self):
        for name, content in (("a.pdf", PDF), ("b.jpg", JPG), ("c.JPEG", JPG), ("d.png", PNG)):
            validate_customer_file(SimpleUploadedFile(name, content))
        validate_photo(SimpleUploadedFile("me.png", PNG))
        validate_society_file(SimpleUploadedFile("reg.pdf", PDF))

    def test_rejects_bad_files(self):
        with self.assertRaisesMessage(ValidationError, "PDF, JPG or PNG"):
            validate_customer_file(SimpleUploadedFile("run.exe", b"MZ" + b"0" * 50))
        with self.assertRaisesMessage(ValidationError, "does not match"):
            validate_customer_file(SimpleUploadedFile("fake.pdf", b"MZ" + b"0" * 50))
        with self.assertRaisesMessage(ValidationError, "does not match"):
            validate_customer_file(SimpleUploadedFile("fake.png", PDF))
        with self.assertRaisesMessage(ValidationError, "JPG or PNG photo"):
            validate_photo(SimpleUploadedFile("scan.pdf", PDF))
        validate_customer_file(SimpleNamespace(_committed=True, name="old.html"))    # already stored: not checked again
        with override_settings(UPLOAD_MAX_MB=1):
            with self.assertRaisesMessage(ValidationError, "larger than 1 MB"):
                validate_customer_file(SimpleUploadedFile("big.pdf", PDF + b"0" * (1024 * 1024)))
            validate_customer_file(SimpleUploadedFile("ok.pdf", PDF + b"0" * 1000))


class CustomerFileTests(MediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.customer = Customer.objects.create(
            full_name="Ali Khan", phone="0300-1234567", cnic="33100-1234567-1",
            cnic_document=SimpleUploadedFile("scan of my cnic.pdf", PDF), photo=SimpleUploadedFile("me.png", PNG))

    def url(self, kind, pk=None):
        return reverse("documents:customer_file", args=[pk or self.customer.pk, kind])

    def test_files_are_stored_under_random_names_and_validated(self):
        self.assertRegex(self.customer.cnic_document.name, r"^cnic/[0-9a-f]{32}\.pdf$")
        self.assertRegex(self.customer.photo.name, r"^customers/[0-9a-f]{32}\.png$")
        self.assertNotIn("scan", self.customer.cnic_document.name)
        field = Customer._meta.get_field
        self.assertIn(validate_customer_file, field("cnic_document").validators)
        self.assertIn(validate_photo, field("photo").validators)

    def test_view_serves_files_to_permitted_users_only(self):
        self.login("admin1")
        r = self.client.get(self.url("cnic"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Cache-Control"], "private, no-store")
        self.assertTrue(r["Content-Disposition"].startswith("inline"))
        r.close()
        photo = self.client.get(self.url("photo"))
        self.assertEqual(photo["Content-Type"], "image/png")
        photo.close()
        self.assertEqual(self.client.get(self.url("other")).status_code, 404)
        self.login("guard1")
        self.assertEqual(self.client.get(self.url("cnic")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url("cnic")).status_code, 302)

    def test_missing_files_are_404(self):
        bare = Customer.objects.create(full_name="No Files", phone="0300-1", cnic="33100-7654321-9")
        self.login("admin1")
        self.assertEqual(self.client.get(self.url("cnic", bare.pk)).status_code, 404)
        os.remove(self.customer.cnic_document.path)
        self.assertEqual(self.client.get(self.url("cnic")).status_code, 404)
        self.assertEqual(self.client.get(self.url("cnic", 99999)).status_code, 404)

    def test_unknown_file_types_are_downloads_only(self):
        folder = os.path.join(settings.MEDIA_ROOT, "cnic")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "legacy.html"), "wb") as handle:
            handle.write(b"<script>alert(1)</script>")
        old = Customer.objects.create(full_name="Old Record", phone="0300-2", cnic="33100-1111111-1",
                                      cnic_document="cnic/legacy.html")
        self.login("admin1")
        r = self.client.get(self.url("cnic", old.pk))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/octet-stream"))
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        r.close()

    def test_detail_page_uses_the_protected_links(self):
        self.login("admin1")
        page = self.client.get(reverse("sales:customer_detail", args=[self.customer.pk]))
        self.assertContains(page, self.url("cnic"))
        self.assertContains(page, self.url("photo"))
        self.assertNotContains(page, "/media/")


class LegalDocumentTests(MediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin",
                                              email="admin@example.com")
        User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")

    def make(self, title, days=None, **kw):
        return SocietyDocument.objects.create(
            title=title, category="legal", file=SimpleUploadedFile(f"{title}.pdf", PDF), original_name=f"{title}.pdf",
            expires_on=None if days is None else self.today + timedelta(days=days), **kw)

    def upload(self, name="Registration Certificate.pdf", content=PDF, **extra):
        data = {"title": "Society registration", "category": "registration", "issued_on": "2025-01-10",
                "expires_on": "", "notes": "", "file": SimpleUploadedFile(name, content)}
        data.update(extra)
        return self.client.post(reverse("documents:legal_new"), data)

    def test_upload_and_download(self):
        self.login("admin1")
        self.assertEqual(self.upload().status_code, 302)
        doc = SocietyDocument.objects.get()
        self.assertRegex(doc.file.name, r"^society_docs/[0-9a-f]{32}\.pdf$")
        self.assertEqual((doc.original_name, doc.uploaded_by, doc.title),
                         ("Registration Certificate.pdf", self.admin, "Society registration"))
        self.assertContains(self.client.get(reverse("documents:legal")), "Society registration")
        r = self.client.get(reverse("documents:legal_download", args=[doc.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertIn('attachment; filename="Registration Certificate.pdf"', r["Content-Disposition"])
        r.close()

    def test_bad_uploads_are_refused(self):
        self.login("admin1")
        self.assertContains(self.upload("virus.exe", b"MZ" + b"0" * 50), "PDF, JPG or PNG")
        self.assertContains(self.upload("fake.pdf", b"MZ" + b"0" * 50), "does not match")
        self.assertContains(self.upload(issued_on="2026-03-01", expires_on="2026-01-01"), "cannot be before")
        self.assertEqual(SocietyDocument.objects.count(), 0)

    def test_only_the_admin_has_access(self):
        doc = self.make("Secret plan")
        urls = [reverse("documents:legal"), reverse("documents:legal_new"), reverse("documents:legal_download", args=[doc.pk])]
        for name in ("acc", "guard1"):
            self.login(name)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 403, f"{name} {url}")
            self.assertEqual(self.client.post(reverse("documents:legal_archive", args=[doc.pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(urls[0]).status_code, 302)

    def test_archive_hides_a_document(self):
        doc = self.make("Hidden title")
        self.login("admin1")
        listing, archive = reverse("documents:legal"), reverse("documents:legal_archive", args=[doc.pk])
        self.assertContains(self.client.get(listing), "Hidden title")
        self.assertEqual(self.client.post(archive).status_code, 302)
        doc.refresh_from_db()
        self.assertTrue(doc.is_archived)
        self.assertIsNotNone(doc.archived_at)
        self.assertNotContains(self.client.get(listing), "Hidden title")
        self.assertContains(self.client.get(listing, {"show": "archived"}), "Hidden title")
        self.client.post(archive)
        doc.refresh_from_db()
        self.assertFalse(doc.is_archived)

    @override_settings(DOCUMENT_EXPIRY_WARNING_DAYS=60)
    def test_expiry_state(self):
        states = [self.make(f"d{i}", days).expiry_state for i, days in enumerate((None, -1, 0, 60, 61))]
        self.assertEqual(states, ["none", "expired", "expiring", "expiring", "ok"])
        self.assertEqual(self.make("ten", 10).days_left, 10)

    @override_settings(DOCUMENT_EXPIRY_WARNING_DAYS=60)
    def test_the_list_warns_about_documents_that_need_attention(self):
        self.make("Expired one", -3)
        self.make("Soon one", 10)
        self.make("Far one", 200)
        self.make("Old archived", -30, is_archived=True)
        self.login("admin1")
        self.assertContains(self.client.get(reverse("documents:legal")), "2 document(s) need attention")

    @override_settings(DOCUMENT_EXPIRY_WARNING_DAYS=60)
    def test_expiry_command_emails_the_admin_once_a_month(self):
        self.make("Expired one", -3)
        self.make("Soon one", 10)
        self.make("Far one", 200)
        self.make("No date", None)
        self.make("Archived old", -30, is_archived=True)
        dry = io.StringIO()
        call_command("check_document_expiry", "--dry-run", stdout=dry)
        self.assertIn("2 document(s) need attention", dry.getvalue())
        self.assertEqual(Notification.objects.count(), 0)
        call_command("check_document_expiry", stdout=io.StringIO())
        notes = list(Notification.objects.filter(kind="general"))
        self.assertEqual(len(notes), 2)
        self.assertEqual({n.recipient for n in notes}, {"admin@example.com"})
        text = " ".join(n.body for n in notes)
        for expected in ("Expired one", "expired on", "Soon one", "10 day(s) left"):
            self.assertIn(expected, text)
        for unexpected in ("Far one", "No date", "Archived old"):
            self.assertNotIn(unexpected, text)
        call_command("check_document_expiry", stdout=io.StringIO())
        self.assertEqual(Notification.objects.count(), 2)                       # no duplicates in the same month