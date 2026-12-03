from datetime import date

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from finance import services
from finance.models import Account, JournalEntry, MonthClosing


def last_month():
    today = timezone.localdate()
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return year, month


class MonthlyLedgerTests(TestCase):
    def setUp(self):
        services.ensure_chart()
        self.cash = Account.objects.get(code="1001")
        self.income = Account.objects.get(code="4009")
        self.admin = User.objects.create_user("adm", password="x-Strong-pass-1", role="society_admin")
        self.boss = User.objects.create_superuser("boss", password="x-Strong-pass-1", role="super_admin")
        self.year, self.month = last_month()
        self.day = date(self.year, self.month, 10)
        services.post_voucher(kind="receipt", date=self.day, amount=5000, account=self.income, money_account=self.cash,
                              memo="Old income", user=self.admin)

    def test_summary_and_close_freezes_figures(self):
        closing = services.close_month(self.year, self.month, self.admin, "ok")
        self.assertEqual(closing.snapshot["money_in"], 5000)
        self.assertEqual(closing.snapshot["income"], 5000)

    def test_cannot_close_current_or_twice(self):
        today = timezone.localdate()
        with self.assertRaises(ValidationError):
            services.close_month(today.year, today.month, self.admin)
        services.close_month(self.year, self.month, self.admin)
        with self.assertRaises(ValidationError):
            services.close_month(self.year, self.month, self.admin)

    def test_closed_month_is_protected(self):
        services.close_month(self.year, self.month, self.admin)
        with self.assertRaises(ValidationError):
            services.post_voucher(kind="receipt", date=self.day, amount=100, account=self.income,
                                  money_account=self.cash, memo="Late", user=self.admin)
        entry = JournalEntry.objects.get(memo="Old income")
        with self.assertRaises(ValidationError):
            entry.delete()

    def test_reopen_is_super_admin_only_and_unlocks(self):
        closing = services.close_month(self.year, self.month, self.admin)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("finance:month_reopen", args=[closing.pk])).status_code, 403)
        self.assertTrue(MonthClosing.objects.filter(pk=closing.pk).exists())
        self.client.force_login(self.boss)
        self.client.post(reverse("finance:month_reopen", args=[closing.pk]))
        self.assertFalse(MonthClosing.objects.filter(pk=closing.pk).exists())

    def test_pages_and_pdf_render(self):
        self.client.force_login(self.admin)
        value = f"{self.year}-{self.month:02d}"
        self.assertContains(self.client.get(reverse("finance:monthly") + f"?month={value}"), "Old income")
        self.client.post(reverse("finance:month_close"), {"month": value})
        self.assertContains(self.client.get(reverse("finance:monthly") + f"?month={value}"), "Closed")
        self.assertContains(self.client.get(reverse("finance:archive")), str(self.year))
        self.assertTrue(self.client.get(reverse("finance:monthly_pdf") + f"?month={value}").content.startswith(b"%PDF"))

    def test_garbage_month_falls_back_to_current(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("finance:monthly") + "?month=banana").status_code, 200)

    def test_staff_without_finance_rights_are_blocked(self):
        guard = User.objects.create_user("g", password="x-Strong-pass-1", role="security_guard")
        self.client.force_login(guard)
        self.assertEqual(self.client.get(reverse("finance:monthly")).status_code, 403)
        self.assertEqual(self.client.get(reverse("finance:archive")).status_code, 403)
