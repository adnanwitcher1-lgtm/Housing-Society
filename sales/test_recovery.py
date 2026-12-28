from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from finance.models import JournalEntry
from society.models import Block, Phase, Plot, Society

from .models import Booking, Customer, Payment
from .services import confirm_booking, record_recovery, refund_payment


class RecoveryTests(TestCase):
    def setUp(self):
        self.society = Society.objects.create(name="AZAN VILLIAS")
        block = Block.objects.create(phase=Phase.objects.create(society=self.society, name="Malik Lal din"), name="Malik Lal din")
        self.plot = Plot.objects.create(block=block, plot_number="104", size_marla="2.5", price=100000)
        customer = Customer.objects.create(society=self.society, full_name="Ali", phone="0300", cnic="33100-1234567-1")
        self.booking = confirm_booking(Booking(customer=customer, plot=self.plot, total_price=100000,
                                               num_installments=4,
                                               first_due_date=timezone.localdate() + timedelta(days=30)))
        self.boss = User.objects.create_superuser("boss", password="x-Strong-pass-1")

    def items(self):
        return list(self.booking.installments.order_by("number"))

    def test_short_payment_stays_pending_and_next_money_fills_it_first(self):
        record_recovery(self.booking, 15000, "cash", "", self.boss)
        first = self.items()[0]
        self.assertEqual((first.status, first.paid_amount, first.remaining), ("pending", 15000, 10000))
        payments = record_recovery(self.booking, 30000, "cash", "", self.boss)
        self.assertEqual([p.amount for p in payments], [10000, 20000])
        self.assertEqual(len({p.voucher_no for p in payments}), 1)
        self.assertEqual([i.paid_amount for i in self.items()], [25000, 20000, 0, 0])
        self.assertEqual(self.booking.total_paid, 45000)
        self.assertEqual(JournalEntry.objects.filter(source_key__startswith="payment:").count(), 3)

    def test_too_much_is_refused_and_nothing_is_saved(self):
        with self.assertRaises(ValidationError):
            record_recovery(self.booking, 100001, "cash", "", self.boss)
        self.assertEqual(Payment.objects.count(), 0)

    def test_refunding_one_part_keeps_the_other(self):
        record_recovery(self.booking, 15000, "cash", "", self.boss)
        second = record_recovery(self.booking, 10000, "cash", "", self.boss)[0]
        refund_payment(second, "wrong entry")
        first = self.items()[0]
        self.assertEqual((first.status, first.paid_amount), ("pending", 15000))

    def test_pages(self):
        self.client.force_login(self.boss)
        url = reverse("sales:recovery")
        self.assertContains(self.client.get(url, {"booking": self.booking.pk}), "Nayi recovery")
        response = self.client.post(url, {"booking": self.booking.pk, "amount": "5000", "method": "cash"})
        page = self.client.get(response["Location"])
        self.assertContains(page, "RECEIPT VOUCHER")
        self.assertContains(page, "Rupees Five Thousand only.")

    def test_rename_keeps_booking_and_adds_map_plots(self):
        call_command("import_azafi_abadi", stdout=StringIO())       # nothing matches "Malik Lal Din" yet
        call_command("use_malik_lal_din", stdout=StringIO())
        self.assertEqual(Society.objects.count(), 2)
        call_command("use_malik_lal_din", apply=True, stdout=StringIO())
        society = Society.objects.get()
        self.assertEqual((society.pk, society.name), (self.society.pk, "Malik Lal Din Azafi Abadi"))
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.plot_id, self.plot.pk)
        self.assertEqual(Plot._base_manager.filter(block__phase__society=society).count(), 108)
