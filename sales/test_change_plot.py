from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from finance.models import JournalEntry
from society.models import Block, Phase, Plot, Society

from .models import Booking, Customer
from .services import change_plot, confirm_booking, record_recovery, refund_payment


class ChangePlotTests(TestCase):
    def setUp(self):
        self.society = Society.objects.create(name="Malik Lal Din")
        block = Block.objects.create(phase=Phase.objects.create(society=self.society, name="P1"), name="B1")
        self.old, self.new = [Plot.objects.create(block=block, plot_number=n, size_marla="2.5", price=100000)
                              for n in ("104", "105")]
        self.customer = Customer.objects.create(society=self.society, full_name="Ali", phone="0300", cnic="33100-1234567-1")
        self.boss = User.objects.create_superuser("boss", password="x-Strong-pass-1")
        self.clerk = User.objects.create_user("clerk", password="x-Strong-pass-1", role=User.Role.ACCOUNTANT)

    def book(self, **kwargs):
        data = {"customer": self.customer, "plot": self.old, "total_price": 100000,
                "first_due_date": timezone.localdate() + timedelta(days=30)}
        data.update(kwargs)
        return confirm_booking(Booking(**data))

    def statuses(self):
        self.old.refresh_from_db()
        self.new.refresh_from_db()
        return self.old.status, self.new.status

    def test_paid_booking_moves_with_its_money(self):
        booking = self.book(down_payment=100000)
        self.assertEqual(self.statuses(), ("sold", "available"))
        entry = JournalEntry.objects.get(source_key=f"booking:{booking.pk}")
        booking = change_plot(booking, self.new.pk, "customer request", self.boss)
        self.assertEqual(self.statuses(), ("available", "sold"))
        self.assertEqual((self.old.owner_name, self.new.owner_name), ("", "Ali"))
        self.assertEqual((booking.plot_id, booking.total_paid), (self.new.pk, 100000))
        entry.refresh_from_db()
        self.assertTrue(entry.memo.endswith("plot 105"))
        self.assertEqual(entry.total, 100000)
        self.assertTrue(AuditEvent.objects.filter(details__contains="customer request").exists())

    def test_only_allowed_people(self):
        booking = self.book(num_installments=4)
        url = reverse("sales:booking_change_plot", args=[booking.pk])
        self.client.force_login(self.clerk)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"plot": self.new.pk, "reason": "x"}).status_code, 403)
        with self.assertRaises(ValidationError):
            change_plot(booking, self.new.pk, "x", self.clerk)
        self.assertEqual(self.client.post(reverse("accounts:plot_change_users"), {"users": [self.clerk.pk]}).status_code, 403)

        self.client.force_login(self.boss)
        self.assertContains(self.client.get(reverse("accounts:permissions")), "clerk")
        self.client.post(reverse("accounts:plot_change_users"), {"users": [self.clerk.pk]})
        self.client.force_login(User.objects.get(pk=self.clerk.pk))
        self.assertContains(self.client.get(url), "105")
        self.client.post(url, {"plot": self.new.pk, "reason": "wrong plot"})
        self.assertEqual(self.statuses(), ("available", "booked"))

    def test_taken_plot_and_missing_reason_are_refused(self):
        booking = self.book(num_installments=4)
        with self.assertRaises(ValidationError):
            change_plot(booking, self.new.pk, " ", self.boss)
        self.new.status = Plot.Status.BOOKED
        self.new.save()
        with self.assertRaises(ValidationError):
            change_plot(booking, self.new.pk, "x", self.boss)
        self.assertEqual(self.statuses()[0], "booked")

    def test_sold_follows_the_money(self):
        booking = self.book(num_installments=1)
        self.assertEqual(self.statuses()[0], "booked")
        payment = record_recovery(booking, 100000, "cash", "", self.boss)[0]
        self.assertEqual(self.statuses()[0], "sold")
        refund_payment(payment, "wrong")
        self.assertEqual(self.statuses()[0], "booked")

    def test_note_number_is_saved_printed_and_unique(self):
        booking = self.book(num_installments=4)
        self.client.force_login(self.boss)
        url = reverse("sales:booking_note_number", args=[booking.pk])
        self.client.post(url, {"note_number": "cln 5652212"})
        booking.refresh_from_db()
        self.assertEqual(booking.note_number, "CLN5652212")
        self.assertContains(self.client.get(reverse("sales:booking_print", args=[booking.pk])), "CODE # CLN5652212")
        other = confirm_booking(Booking(customer=self.customer, plot=self.new, total_price=100000, num_installments=2,
                                        first_due_date=timezone.localdate() + timedelta(days=30)))
        self.client.post(reverse("sales:booking_note_number", args=[other.pk]), {"note_number": "CLN5652212"})
        other.refresh_from_db()
        self.assertEqual(other.note_number, "")

    def test_ledger_shows_received_and_balance(self):
        booking = self.book(booking_amount=10000, num_installments=3)
        record_recovery(booking, 20000, "cash", "", self.boss)
        self.client.force_login(self.boss)
        response = self.client.get(reverse("sales:customer_ledger", args=[self.customer.pk]))
        self.assertEqual(response.context["totals"], {"price": 100000, "paid": 30000, "balance": 70000})
        self.assertEqual([r["balance"] for r in response.context["sections"][0]["rows"]], [90000, 70000])
