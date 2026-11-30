import io
import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from notifications import reminders
from notifications import services as notify
from notifications.models import Notification
from sales import services as sales
from sales.models import Booking, Customer, Installment
from society.models import Block, Phase, Plot, Society

User = get_user_model()
NO_WA = {"WHATSAPP_TOKEN": "", "WHATSAPP_PHONE_NUMBER_ID": "", "WHATSAPP_TEMPLATE_NAME": ""}
WA = {"WHATSAPP_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "123", "WHATSAPP_TEMPLATE_NAME": ""}


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        society = Society.objects.create(name="Green Valley")
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="Phase 1"), name="A")
        self.plot = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=1000000)
        self.customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567",
                                                email="ali@example.com", cnic="33100-1234567-1")
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")

    def confirmed_booking(self):
        booking = Booking(customer=self.customer, plot=self.plot, total_price=1000000, booking_amount=100000,
                          down_payment=100000, num_installments=4, first_due_date=self.today + timedelta(days=30))
        return sales.confirm_booking(booking)

    def installment_due(self, days_from_today, customer=None):
        booking = Booking.objects.create(customer=customer or self.customer, plot=self.plot, total_price=1000000,
                                         first_due_date=self.today)
        return Installment.objects.create(booking=booking, number=1, amount=50000,
                                          due_date=self.today + timedelta(days=days_from_today))

    def only_phone_customer(self):
        return Customer.objects.create(full_name="Bilal", phone="03007654321", email="", cnic="33100-7654321-9")


class PhoneTests(TestCase):
    def test_normalize_phone(self):
        self.assertEqual(notify.normalize_phone("0300-1234567"), "923001234567")
        self.assertEqual(notify.normalize_phone("+92 300 1234567"), "923001234567")
        self.assertEqual(notify.normalize_phone("3001234567"), "923001234567")
        self.assertEqual(notify.normalize_phone(""), "")


class QueueTests(Base):
    def test_queue_creates_both_channels_and_dedupes(self):
        first = notify.queue(self.customer, Notification.Kind.GENERAL, "Hi", "Hello", dedupe_key="x:1")
        again = notify.queue(self.customer, Notification.Kind.GENERAL, "Hi", "Hello", dedupe_key="x:1")
        self.assertEqual(len(first), 2)
        self.assertEqual(again, [])
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(Notification.objects.get(channel="whatsapp").recipient, "923001234567")

    def test_reminder_schedule(self):
        self.installment_due(3)      # offset -3 -> reminder
        self.installment_due(-7)     # 7 days overdue
        self.installment_due(5)      # no matching offset
        self.assertEqual(reminders.queue_due_reminders(self.today), 4)
        self.assertEqual(reminders.queue_due_reminders(self.today), 0)   # running again adds nothing
        self.assertIn("due on", Notification.objects.filter(kind="reminder").first().body)
        self.assertIn("overdue", Notification.objects.filter(kind="overdue").first().body)

    def test_booking_confirmation_queues_message(self):
        booking = self.confirmed_booking()
        notes = Notification.objects.filter(kind="booking")
        self.assertEqual(notes.count(), 2)
        self.assertIn(booking.reference, notes.first().body)

    def test_payment_verified_queues_receipt_message(self):
        booking = self.confirmed_booking()
        payment = sales.record_payment(booking.installments.first(), "cash", "", self.admin)
        notes = Notification.objects.filter(kind="payment")
        self.assertEqual(notes.count(), 2)
        self.assertIn(payment.receipt_no, notes.first().body)

    def test_notification_failure_does_not_block_payment(self):
        booking = self.confirmed_booking()
        with mock.patch("notifications.events.payment_verified", side_effect=RuntimeError("boom")):
            with self.assertLogs("sales.services", level="ERROR"):
                payment = sales.record_payment(booking.installments.first(), "cash", "", self.admin)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "verified")


class DispatchTests(Base):
    def test_email_is_sent(self):
        customer = Customer.objects.create(full_name="Sana", phone="", email="sana@example.com", cnic="33100-1111111-1")
        notify.queue(customer, Notification.Kind.GENERAL, "Hello", "Body text")
        stats = notify.dispatch_pending()
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["sana@example.com"])

    @mock.patch.dict(os.environ, NO_WA)
    def test_whatsapp_without_credentials_is_skipped(self):
        notify.queue(self.only_phone_customer(), Notification.Kind.GENERAL, "Hi", "Body")
        notify.dispatch_pending()
        self.assertEqual(Notification.objects.get().status, "skipped")

    @mock.patch.dict(os.environ, WA)
    def test_whatsapp_text_message(self):
        notify.queue(self.only_phone_customer(), Notification.Kind.GENERAL, "Hi", "Body")
        with mock.patch("notifications.channels.requests.post") as post:
            post.return_value = mock.Mock(ok=True, status_code=200, text="")
            notify.dispatch_pending()
        self.assertEqual(Notification.objects.get().status, "sent")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["type"], "text")
        self.assertEqual(payload["to"], "923007654321")

    @mock.patch.dict(os.environ, {**WA, "WHATSAPP_TEMPLATE_NAME": "installment_reminder"})
    def test_whatsapp_template_message_has_no_line_breaks(self):
        notify.queue(self.only_phone_customer(), Notification.Kind.GENERAL, "Hi", "Line one\nLine two")
        with mock.patch("notifications.channels.requests.post") as post:
            post.return_value = mock.Mock(ok=True, status_code=200, text="")
            notify.dispatch_pending()
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["template"]["components"][0]["parameters"][0]["text"], "Line one Line two")

    @mock.patch.dict(os.environ, WA)
    def test_failed_send_is_retried_up_to_three_times(self):
        notify.queue(self.only_phone_customer(), Notification.Kind.GENERAL, "Hi", "Body")
        with mock.patch("notifications.channels.requests.post") as post:
            post.return_value = mock.Mock(ok=False, status_code=400, text="bad request")
            for _ in range(5):
                notify.dispatch_pending()
        note = Notification.objects.get()
        self.assertEqual(note.status, "failed")
        self.assertEqual(note.attempts, 3)
        self.assertEqual(post.call_count, 3)


class CommandAndViewTests(Base):
    def test_dry_run_saves_nothing(self):
        self.installment_due(3)
        out = io.StringIO()
        call_command("send_notifications", "--dry-run", stdout=out)
        self.assertIn("Would queue 2", out.getvalue())
        self.assertEqual(Notification.objects.count(), 0)

    @mock.patch.dict(os.environ, NO_WA)
    def test_command_queues_and_sends(self):
        self.installment_due(3)
        out = io.StringIO()
        call_command("send_notifications", stdout=out)
        self.assertEqual(Notification.objects.get(channel="email").status, "sent")
        self.assertEqual(Notification.objects.get(channel="whatsapp").status, "skipped")
        self.assertIn("Queued 2", out.getvalue())

    def test_log_page_for_admin(self):
        notify.queue(self.customer, Notification.Kind.GENERAL, "Hi", "Hello there")
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("notifications:log"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Hello there")

    def test_log_page_blocked_for_guard(self):
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("notifications:log")).status_code, 403)