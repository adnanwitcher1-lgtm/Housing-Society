from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from finance import services, statements
from finance.models import Account, JournalEntry, JournalLine
from reports import builders

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        services.ensure_chart()

        def acc(code):
            return Account.objects.get(code=code)

        self.cash, self.bank, self.fund = acc("1001"), acc("1002"), acc("3001")
        self.sales, self.other_income = acc("4001"), acc("4009")
        self.salary, self.power = acc("5001"), acc("5002")
        self.today = timezone.localdate()
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")

    def v(self, kind, amount, account, money, **kw):
        return services.post_voucher(kind=kind, date=kw.pop("date", self.today), amount=amount, account=account,
                                     money_account=money, memo=kw.pop("memo", "Test entry"), user=self.admin, **kw)

    def bal(self, account):
        return statements.account_balance(account)


class ChartTests(Base):
    def test_default_chart_is_created_once(self):
        before = Account.objects.count()
        services.ensure_chart()
        self.assertEqual(Account.objects.count(), before)
        self.assertEqual(before, len(services.DEFAULT_CHART))
        self.assertEqual((self.cash.kind, self.bank.kind, self.cash.is_system), ("cash", "bank", True))


class PostingTests(Base):
    def test_receipt_posts_a_balanced_entry(self):
        e = self.v("receipt", 50000, self.sales, self.cash, party="Ali", reference="R-1")
        sides = {line.account.code: (line.debit, line.credit) for line in e.lines.select_related("account")}
        self.assertEqual(sides, {"1001": (50000, 0), "4001": (0, 50000)})
        self.assertEqual((self.bal(self.cash), self.bal(self.sales)), (50000, 50000))
        self.assertTrue(e.number.startswith("JV-"))
        self.assertEqual(e.created_by, self.admin)

    def test_payment_reduces_the_money_account(self):
        self.v("receipt", 100000, self.fund, self.bank)
        self.v("payment", 10000, self.power, self.bank, party="LESCO")
        self.assertEqual((self.bal(self.bank), self.bal(self.power)), (90000, 10000))

    def test_transfer_moves_money_between_cash_and_bank(self):
        self.v("receipt", 20000, self.fund, self.cash)
        self.v("transfer", 5000, self.bank, self.cash)           # from cash to bank
        self.assertEqual((self.bal(self.cash), self.bal(self.bank)), (15000, 5000))

    def test_voucher_rules(self):
        with self.assertRaisesMessage(ValidationError, "must credit an income"):
            self.v("receipt", 100, self.salary, self.cash)
        with self.assertRaisesMessage(ValidationError, "non-cash"):
            self.v("payment", 100, self.cash, self.bank)
        with self.assertRaisesMessage(ValidationError, "non-cash"):
            self.v("payment", 100, self.fund, self.cash)
        with self.assertRaisesMessage(ValidationError, "two different"):
            self.v("transfer", 100, self.cash, self.cash)
        with self.assertRaisesMessage(ValidationError, "two different"):
            self.v("transfer", 100, self.salary, self.cash)
        with self.assertRaisesMessage(ValidationError, "cash or bank"):
            self.v("receipt", 100, self.sales, self.other_income)
        with self.assertRaisesMessage(ValidationError, "more than zero"):
            self.v("receipt", 0, self.sales, self.cash)
        with self.assertRaisesMessage(ValidationError, "Unknown voucher"):
            self.v("barter", 100, self.sales, self.cash)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_entry_must_balance(self):
        def post(lines):
            return services.post_entry(date=self.today, memo="Manual", lines=lines)

        with self.assertRaisesMessage(ValidationError, "must be equal"):
            post([(self.cash, 100, 0), (self.sales, 0, 90)])
        with self.assertRaisesMessage(ValidationError, "at least two"):
            post([(self.cash, 100, 0)])
        with self.assertRaisesMessage(ValidationError, "either a debit or a credit"):
            post([(self.cash, 100, 100), (self.sales, 0, 0)])
        with self.assertRaisesMessage(ValidationError, "either a debit or a credit"):
            post([(self.cash, -5, 0), (self.sales, 0, -5)])
        self.assertEqual(JournalEntry.objects.count(), 0)
        entry = post([(self.power, 300, 0), (self.salary, 0, 300)])      # a plain journal voucher
        self.assertEqual((entry.voucher, entry.total), ("journal", 300))

    def test_future_date_and_missing_description_are_refused(self):
        with self.assertRaisesMessage(ValidationError, "future"):
            self.v("receipt", 100, self.sales, self.cash, date=self.today + timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "description"):
            self.v("receipt", 100, self.sales, self.cash, memo="  ")

    def test_inactive_account_is_refused(self):
        Account.objects.filter(pk=self.power.pk).update(is_active=False)
        self.power.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "not active"):
            self.v("payment", 100, self.power, self.cash)

    def test_source_key_makes_posting_idempotent(self):
        lines = [(self.cash, 700, 0), (self.sales, 0, 700)]
        first = services.post_entry(date=self.today, memo="Auto", lines=lines, voucher="auto", source_key="payment:12")
        second = services.post_entry(date=self.today, memo="Auto", lines=lines, voucher="auto", source_key="payment:12")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual((JournalEntry.objects.count(), JournalLine.objects.count()), (1, 2))

    def test_reverse_entry(self):
        e = self.v("receipt", 50000, self.sales, self.cash)
        r = services.reverse_entry(e, self.admin)
        self.assertEqual((self.bal(self.cash), self.bal(self.sales)), (0, 0))
        self.assertTrue(e.is_reversed)
        self.assertEqual((r.reversal_of, r.date), (e, self.today))
        self.assertTrue(r.memo.startswith("Reversal of JV-"))
        with self.assertRaisesMessage(ValidationError, "already been reversed"):
            services.reverse_entry(e, self.admin)
        with self.assertRaisesMessage(ValidationError, "cannot be reversed"):
            services.reverse_entry(r, self.admin)

    def test_reversal_is_allowed_even_if_an_account_was_deactivated_later(self):
        e = self.v("receipt", 100, self.sales, self.cash)
        Account.objects.filter(pk=self.sales.pk).update(is_active=False)
        services.reverse_entry(e, self.admin)
        self.assertEqual(self.bal(self.cash), 0)

    def test_database_rejects_a_two_sided_line(self):
        e = self.v("receipt", 100, self.sales, self.cash)
        with self.assertRaises(IntegrityError), transaction.atomic():
            JournalLine.objects.create(entry=e, account=self.cash, debit=5, credit=5)

    def test_create_account_rules(self):
        with self.assertRaisesMessage(ValidationError, "2 to 10"):
            services.create_account(code="A-1", name="X", account_type="expense")
        with self.assertRaisesMessage(ValidationError, "already used"):
            services.create_account(code="5002", name="X", account_type="expense")
        with self.assertRaisesMessage(ValidationError, "Only an asset"):
            services.create_account(code="5060", name="X", account_type="expense", kind="cash")
        with self.assertRaisesMessage(ValidationError, "account type"):
            services.create_account(code="5061", name="X", account_type="nonsense")
        account = services.create_account(code="  ba2 ", name="Second Bank", account_type="asset", kind="bank")
        self.assertEqual((account.code, account.is_money, account.is_system), ("BA2", True, False))


class StatementTests(Base):
    def test_trial_balance_balances(self):
        self.v("receipt", 100000, self.fund, self.bank)
        self.v("receipt", 50000, self.sales, self.cash)
        self.v("payment", 20000, self.salary, self.cash)
        rows = {a.code: (d, c) for a, d, c in statements.trial_balance(self.today)}
        self.assertEqual(rows, {"1001": (30000, 0), "1002": (100000, 0), "3001": (0, 100000),
                                "4001": (0, 50000), "5001": (20000, 0)})
        self.assertEqual(sum(d for d, _ in rows.values()), sum(c for _, c in rows.values()))

    def test_profit_and_loss_for_a_period(self):
        self.v("receipt", 80000, self.sales, self.cash)
        self.v("receipt", 2000, self.other_income, self.cash)
        self.v("payment", 30000, self.salary, self.cash)
        self.v("payment", 10000, self.power, self.cash)
        self.v("receipt", 5000, self.sales, self.cash, date=self.today - timedelta(days=40))     # outside the period
        pl = statements.profit_and_loss(self.today - timedelta(days=5), self.today)
        self.assertEqual([(a.code, amt) for a, amt in pl["income"]], [("4001", 80000), ("4009", 2000)])
        self.assertEqual([(a.code, amt) for a, amt in pl["expense"]], [("5001", 30000), ("5002", 10000)])
        self.assertEqual((pl["total_income"], pl["total_expense"], pl["net"]), (82000, 40000, 42000))
        wide = statements.profit_and_loss(self.today - timedelta(days=60), self.today)
        self.assertEqual(wide["total_income"], 87000)

    def test_balance_sheet_balances(self):
        self.v("receipt", 100000, self.fund, self.bank)
        self.v("receipt", 50000, self.sales, self.cash)
        self.v("payment", 20000, self.salary, self.cash)
        bs = statements.balance_sheet(self.today)
        self.assertEqual(bs["earnings"], 30000)
        self.assertEqual(bs["total_assets"], 130000)
        self.assertEqual(bs["liabilities_and_equity"], 130000)
        self.assertEqual(bs["total_equity"], 130000)

    def test_daily_cash_report(self):
        yesterday = self.today - timedelta(days=1)
        self.v("receipt", 10000, self.sales, self.cash, date=yesterday)
        self.v("payment", 3000, self.power, self.cash)
        self.v("transfer", 2000, self.bank, self.cash)           # moves money between cash and bank: not counted
        data = statements.daily_cash(yesterday, self.today)
        self.assertEqual([(r["date"], r["opening"], r["money_in"], r["money_out"], r["closing"]) for r in data["rows"]],
                         [(yesterday, 0, 10000, 0, 10000), (self.today, 10000, 0, 3000, 7000)])
        self.assertEqual((data["opening"], data["total_in"], data["total_out"], data["closing"]), (0, 10000, 3000, 7000))
        self.assertEqual(statements.daily_cash(self.today, self.today)["opening"], 10000)

    def test_ledger_running_balance(self):
        yesterday = self.today - timedelta(days=1)
        self.v("receipt", 10000, self.sales, self.cash, date=self.today - timedelta(days=2))
        self.v("payment", 3000, self.power, self.cash, date=yesterday)
        self.v("receipt", 5000, self.sales, self.cash)
        data = statements.ledger(self.cash, yesterday, self.today)
        self.assertEqual(data["opening"], 10000)
        self.assertEqual([r["running"] for r in data["rows"]], [7000, 12000])
        self.assertEqual(data["closing"], 12000)
        income = statements.ledger(self.sales, yesterday, self.today)             # a credit-side account
        self.assertEqual((income["opening"], income["closing"]), (10000, 15000))


class ViewTests(Base):
    def voucher_data(self, **changes):
        data = {"kind": "payment", "date": self.today.isoformat(), "amount": "2500", "account": self.power.pk,
                "money_account": self.cash.pk, "memo": "Street light bill", "party": "LESCO", "reference": "INV-1"}
        data.update(changes)
        return data

    def test_home_page_and_permissions(self):
        self.client.login(username="admin1", password="pass12345")
        self.assertContains(self.client.get(reverse("finance:home")), "Cash in Hand")
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.get(reverse("finance:home")).status_code, 200)
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("finance:home")).status_code, 403)

    def test_voucher_form(self):
        url = reverse("finance:voucher_new")
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, self.voucher_data())
        self.assertEqual(r.status_code, 302)
        entry = JournalEntry.objects.get()
        self.assertEqual((entry.total, entry.party, entry.created_by.username), (2500, "LESCO", "acc"))
        self.assertEqual(self.client.post(url, self.voucher_data(amount="0")).status_code, 200)
        future = self.client.post(url, self.voucher_data(date=(self.today + timedelta(days=1)).isoformat()))
        self.assertContains(future, "future")
        self.assertEqual(JournalEntry.objects.count(), 1)
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_entries_list_and_filters(self):
        self.v("payment", 100, self.salary, self.cash, memo="Salary March", date=self.today - timedelta(days=30))
        self.v("payment", 200, self.power, self.cash, memo="Electric bill")
        self.client.login(username="admin1", password="pass12345")
        url = reverse("finance:entries")
        both = self.client.get(url)
        self.assertContains(both, "Salary March")
        self.assertContains(both, "Electric bill")
        by_text = self.client.get(url, {"q": "Salary"})
        self.assertContains(by_text, "Salary March")
        self.assertNotContains(by_text, "Electric bill")
        by_date = self.client.get(url, {"from": self.today.isoformat()})
        self.assertContains(by_date, "Electric bill")
        self.assertNotContains(by_date, "Salary March")
        by_account = self.client.get(url, {"account": self.salary.pk})
        self.assertContains(by_account, "Salary March")
        self.assertNotContains(by_account, "Electric bill")

    def test_entry_detail_and_reverse(self):
        e = self.v("payment", 2500, self.power, self.cash, memo="Street light bill", party="LESCO")
        self.client.login(username="acc", password="pass12345")
        page = self.client.get(reverse("finance:entry", args=[e.pk]))
        self.assertContains(page, "Street light bill")
        self.assertContains(page, e.number)
        reverse_url = reverse("finance:entry_reverse", args=[e.pk])
        self.assertEqual(self.client.post(reverse_url).status_code, 302)
        self.assertTrue(e.is_reversed)
        self.assertEqual(self.bal(self.power), 0)
        again = self.client.post(reverse_url, follow=True)
        self.assertContains(again, "already been reversed")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("finance:entry", args=[e.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse_url).status_code, 403)

    def test_accounts_page_add_and_toggle(self):
        self.client.login(username="admin1", password="pass12345")
        url = reverse("finance:accounts")
        self.assertContains(self.client.get(url), "Electricity")
        r = self.client.post(url, {"code": "5050", "name": "Security Staff", "account_type": "expense", "kind": ""})
        self.assertEqual(r.status_code, 302)
        new = Account.objects.get(code="5050")
        dup = self.client.post(url, {"code": "5002", "name": "Again", "account_type": "expense", "kind": ""}, follow=True)
        self.assertContains(dup, "already used")
        bad = self.client.post(url, {"code": "5060", "name": "X", "account_type": "expense", "kind": "cash"}, follow=True)
        self.assertContains(bad, "Only an asset")
        self.assertFalse(Account.objects.filter(code="5060").exists())
        self.client.post(reverse("finance:account_toggle", args=[new.pk]))
        new.refresh_from_db()
        self.assertFalse(new.is_active)
        builtin = self.client.post(reverse("finance:account_toggle", args=[self.cash.pk]), follow=True)
        self.assertContains(builtin, "Built-in")
        used = services.create_account(code="5070", name="Misc", account_type="expense")
        self.v("payment", 100, used, self.cash)
        refused = self.client.post(reverse("finance:account_toggle", args=[used.pk]), follow=True)
        self.assertContains(refused, "zero balance")
        used.refresh_from_db()
        self.assertTrue(used.is_active)

    def test_ledger_page(self):
        self.v("payment", 2500, self.power, self.cash, memo="Street light bill")
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("finance:ledger"), {"account": self.cash.pk, "from": (self.today - timedelta(days=3)).isoformat(),
                                                         "to": self.today.isoformat()})
        self.assertContains(r, "Opening balance")
        self.assertContains(r, "Street light bill")
        self.assertEqual(self.client.get(reverse("finance:ledger")).status_code, 200)

    def test_report_pages_and_excel(self):
        self.v("receipt", 5000, self.sales, self.cash)
        self.client.login(username="admin1", password="pass12345")
        for key in ("fin_pl", "fin_bs", "fin_tb", "fin_cash"):
            self.assertEqual(self.client.get(reverse("reports:report", args=[key])).status_code, 200, key)
            export = self.client.get(reverse("reports:export", args=[key]))
            self.assertEqual(export.status_code, 200, key)
            self.assertIn("spreadsheetml", export["Content-Type"])
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("reports:report", args=["fin_pl"])).status_code, 403)


class ReportBuilderTests(Base):
    def test_builders(self):
        self.v("receipt", 100000, self.fund, self.bank)
        self.v("receipt", 80000, self.sales, self.cash)
        self.v("payment", 30000, self.salary, self.cash)
        pl = builders.fin_profit_loss(self.today, self.today)
        self.assertEqual(pl["rows"], [["Income", "4001 - Plot Sales (Booking & Installments)", 80000],
                                      ["Expense", "5001 - Salaries & Wages", 30000]])
        self.assertEqual(pl["footer"][2], 50000)
        tb = builders.fin_trial_balance(self.today, self.today)
        self.assertEqual((tb["footer"][3], tb["footer"][4]), (180000, 180000))
        bs = builders.fin_balance_sheet(self.today, self.today)
        self.assertEqual(bs["footer"][2], 150000)
        self.assertEqual(bs["rows"][-1], ["Total", "Liabilities + equity", 150000])
        cash = builders.fin_daily_cash(self.today, self.today)
        self.assertEqual(cash["footer"], ["TOTAL", 0, 180000, 30000, 150000])