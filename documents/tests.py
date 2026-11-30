from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from documents import pdfs, services
from documents.models import IssuedDocument
from sales import services as sales
from sales.models import Booking, Customer, Installment
from society.models import Block, Phase, Plot, Society

User = get_user_model()


@override_settings(NOC_VALIDITY_DAYS=30)
class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        society = Society.objects.create(name="Green Valley", address="Faisalabad", registration_no="REG-1")
        self.block = Block.objects.create(phase=Phase.objects.create(society=society, name="Phase 1"), name="A")
        self.plot = Plot.objects.create(block=self.block, plot_number="A-1", size_marla=5, price=1000000)
        self.customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567", email="ali@example.com",
                                                cnic="33100-1234567-1", address="House 5, Faisalabad")
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.booking = self.book(self.plot, installments=4)

    def book(self, plot, installments=4):
        return sales.confirm_booking(Booking(
            customer=self.customer, plot=plot, total_price=plot.price, booking_amount=100000, down_payment=100000,
            num_installments=installments, first_due_date=self.today + timedelta(days=30)))

    def issue(self, doc_type="allotment", purpose="Transfer of the plot", booking=None):
        return services.issue(booking or self.booking, doc_type, self.admin, purpose)

    def login(self, name):
        self.client.login(username=name, password="pass12345")


class IssueTests(Base):
    def test_issue_allotment_and_agreement(self):
        a = self.issue("allotment")
        g = self.issue("agreement")
        self.assertEqual((a.number, g.number), (f"ALT-{a.pk:04d}", f"AGR-{g.pk:04d}"))
        self.assertEqual((a.status, a.state, a.holder_name, a.issued_by), ("valid", "valid", "Ali Khan", self.admin))
        self.assertIn("A-1", a.plot_label)
        self.assertEqual((len(a.token), a.valid_until, a.purpose), (32, None, ""))
        self.assertNotEqual(a.token, g.token)

    def test_one_valid_copy_per_type(self):
        first = self.issue("allotment")
        with self.assertRaisesMessage(ValidationError, "already exists"):
            self.issue("allotment")
        services.revoke(first, self.admin, "Name correction")
        second = self.issue("allotment")
        self.assertEqual(second.status, "valid")
        with self.assertRaises(IntegrityError), transaction.atomic():
            IssuedDocument.objects.create(booking=self.booking, doc_type="allotment", holder_name="x", plot_label="x")

    def test_noc_rules(self):
        with self.assertRaisesMessage(ValidationError, "purpose"):
            self.issue("noc", purpose="  ")
        with self.assertRaisesMessage(ValidationError, "120"):
            self.issue("noc", purpose="x" * 121)
        first = self.booking.installments.get(number=1)
        Installment.objects.filter(pk=first.pk).update(due_date=self.today - timedelta(days=5))
        with self.assertRaisesMessage(ValidationError, "overdue"):
            self.issue("noc")
        Installment.objects.filter(pk=first.pk).update(due_date=self.today + timedelta(days=30))
        payment = sales.record_payment(first, "cheque", "CH-1", self.admin)
        with self.assertRaisesMessage(ValidationError, "waiting"):
            self.issue("noc")
        sales.verify_payment(payment, self.admin)
        noc = self.issue("noc", purpose="Construction on the plot")
        self.assertEqual((noc.purpose, noc.valid_until), ("Construction on the plot", self.today + timedelta(days=30)))
        self.assertEqual(self.issue("noc", purpose="Bank financing").status, "valid")        # several NOCs are fine
        self.assertEqual(self.booking.issued_documents.filter(doc_type="noc").count(), 2)

    def test_only_confirmed_bookings(self):
        sales.cancel_booking(self.booking, "Changed mind")
        with self.assertRaisesMessage(ValidationError, "confirmed"):
            self.issue("allotment")
        with self.assertRaisesMessage(ValidationError, "Unknown"):
            services.issue(self.booking, "bogus", self.admin)

    def test_cancelling_a_booking_revokes_its_documents(self):
        docs = [self.issue("allotment"), self.issue("agreement"), self.issue("noc")]
        sales.cancel_booking(self.booking, "Changed mind")
        for doc in docs:
            doc.refresh_from_db()
            self.assertEqual((doc.status, doc.revoke_reason, doc.revoked_by), ("revoked", "Booking cancelled", None))
            self.assertIsNotNone(doc.revoked_at)

    def test_revoke_rules(self):
        doc = self.issue("allotment")
        with self.assertRaisesMessage(ValidationError, "reason"):
            services.revoke(doc, self.admin, "  ")
        revoked = services.revoke(doc, self.admin, "Issued by mistake")
        self.assertEqual((revoked.status, revoked.revoked_by, revoked.revoke_reason), ("revoked", self.admin, "Issued by mistake"))
        with self.assertRaisesMessage(ValidationError, "already"):
            services.revoke(doc, self.admin, "Again")

    def test_state_expired_and_precedence(self):
        noc = self.issue("noc")
        IssuedDocument.objects.filter(pk=noc.pk).update(valid_until=self.today - timedelta(days=1))
        noc.refresh_from_db()
        self.assertEqual(noc.state, "expired")
        services.revoke(noc, self.admin, "Withdrawn")
        noc.refresh_from_db()
        self.assertEqual(noc.state, "revoked")

    def test_mask_name(self):
        self.assertEqual(services.mask_name("Ali Khan"), "Ali K.")
        self.assertEqual(services.mask_name("Muhammad Ali Raza"), "Muhammad A. R.")
        self.assertEqual(services.mask_name("Sana"), "Sana")
        self.assertEqual(services.mask_name(""), "")


class PdfTests(Base):
    def test_all_documents_build_including_revoked_ones(self):
        for doc_type in ("allotment", "agreement", "noc"):
            doc = self.issue(doc_type)
            url = f"https://example.com/documents/verify/{doc.token}/"
            build = getattr(pdfs, f"build_{doc_type}_pdf")
            self.assertTrue(build(doc, url).startswith(b"%PDF"), doc_type)
            services.revoke(doc, self.admin, "Test")
            doc.refresh_from_db()
            self.assertTrue(build(doc, url).startswith(b"%PDF"), f"{doc_type} revoked")

    def test_a_long_agreement_flows_onto_more_pages(self):
        plot = Plot.objects.create(block=self.block, plot_number="A-2", size_marla=5, price=1000000)
        long_booking = self.book(plot, installments=60)
        doc = services.issue(long_booking, "agreement", self.admin)
        data = pdfs.build_agreement_pdf(doc, "https://example.com/documents/verify/x/")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertGreater(len(data), len(pdfs.build_agreement_pdf(self.issue("agreement"), "https://example.com/v/")))

    def test_pdf_view_passes_the_verification_address(self):
        doc = self.issue("noc")
        self.login("admin1")
        with mock.patch("documents.views.pdfs.build_noc_pdf", return_value=b"%PDF-fake") as build:
            r = self.client.get(reverse("documents:pdf", args=[doc.pk]))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"))
        address = build.call_args.args[1]
        self.assertTrue(address.startswith("http"))
        self.assertTrue(address.endswith(f"/documents/verify/{doc.token}/"))
        real = self.client.get(reverse("documents:pdf", args=[doc.pk]))
        self.assertTrue(real.content.startswith(b"%PDF"))


class VerifyTests(Base):
    def test_public_verification_page(self):
        doc = self.issue("allotment")
        self.client.logout()
        url = reverse("documents:verify", args=[doc.token])
        page = self.client.get(url)
        self.assertContains(page, "Valid document")
        self.assertContains(page, doc.number)
        self.assertContains(page, "Ali K.")
        self.assertNotContains(page, "Khan")
        self.assertNotContains(page, self.customer.cnic)
        self.assertNotContains(page, self.customer.phone)
        services.revoke(doc, self.admin, "Mistake")
        self.assertContains(self.client.get(url), "Revoked document")
        noc = self.issue("noc")
        IssuedDocument.objects.filter(pk=noc.pk).update(valid_until=self.today - timedelta(days=1))
        self.assertContains(self.client.get(reverse("documents:verify", args=[noc.token])), "Expired document")
        self.assertEqual(self.client.get(reverse("documents:verify", args=["0" * 32])).status_code, 404)


class ViewTests(Base):
    def test_home_search_and_filter(self):
        alt = self.issue("allotment")
        self.issue("noc")
        self.login("admin1")
        r = self.client.get(reverse("documents:home"), {"q": "Ali"})
        self.assertContains(r, reverse("documents:booking", args=[self.booking.pk]))
        self.assertContains(r, alt.number)
        only_noc = self.client.get(reverse("documents:home"), {"type": "noc"})
        self.assertNotContains(only_noc, alt.number)
        self.assertNotContains(self.client.get(reverse("documents:home"), {"q": "Nobody"}), alt.number)

    def test_booking_page_lists_the_other_documents(self):
        payment = sales.record_payment(self.booking.installments.get(number=1), "cash", "", self.admin)
        self.login("admin1")
        r = self.client.get(reverse("documents:booking", args=[self.booking.pk]))
        self.assertContains(r, reverse("sales:receipt_pdf", args=[payment.pk]))
        self.assertContains(r, reverse("sales:booking_print", args=[self.booking.pk]))
        self.assertContains(r, "Issue allotment letter")

    def test_issue_and_revoke_views(self):
        self.login("admin1")
        issue = lambda doc_type, data=None: self.client.post(
            reverse("documents:issue", args=[self.booking.pk, doc_type]), data or {})
        self.assertEqual(issue("allotment").status_code, 302)
        doc = IssuedDocument.objects.get(doc_type="allotment")
        self.assertContains(self.client.post(reverse("documents:issue", args=[self.booking.pk, "noc"]), {}, follow=True), "purpose")
        self.assertEqual(IssuedDocument.objects.filter(doc_type="noc").count(), 0)
        self.assertContains(self.client.post(reverse("documents:issue", args=[self.booking.pk, "bogus"]), {}, follow=True), "Unknown")
        self.assertEqual(issue("noc", {"purpose": "Bank financing"}).status_code, 302)
        self.assertEqual(IssuedDocument.objects.filter(doc_type="noc").count(), 1)
        revoke = reverse("documents:revoke", args=[doc.pk])
        self.assertContains(self.client.post(revoke, {"reason": ""}, follow=True), "reason")
        self.assertEqual(self.client.post(revoke, {"reason": "Wrong name"}).status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "revoked")

    def test_role_permissions(self):
        doc = self.issue("allotment")
        for name, role in (("rec", "receptionist"), ("acc", "accountant"), ("mgr", "sales_manager"), ("guard1", "security_guard")):
            User.objects.create_user(name, password="pass12345", role=role)
        issue_agreement = reverse("documents:issue", args=[self.booking.pk, "agreement"])
        revoke = reverse("documents:revoke", args=[doc.pk])
        self.login("guard1")
        self.assertEqual(self.client.get(reverse("documents:home")).status_code, 403)
        self.assertEqual(self.client.get(reverse("documents:pdf", args=[doc.pk])).status_code, 403)
        self.login("mgr")
        self.assertEqual(self.client.get(reverse("documents:home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("documents:pdf", args=[doc.pk])).status_code, 200)
        self.assertEqual(self.client.post(issue_agreement).status_code, 403)                  # view only
        self.login("rec")
        self.assertEqual(self.client.post(issue_agreement).status_code, 302)                  # may issue
        self.assertTrue(IssuedDocument.objects.filter(doc_type="agreement").exists())
        self.assertEqual(self.client.post(revoke, {"reason": "x"}).status_code, 403)          # may not revoke
        self.login("acc")
        self.assertEqual(self.client.post(revoke, {"reason": "x"}).status_code, 403)
        self.login("admin1")
        self.assertEqual(self.client.post(revoke, {"reason": "Wrong plot"}).status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "revoked")