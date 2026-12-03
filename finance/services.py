"""Business rules for the general ledger (Module 13)."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

import calendar
from datetime import date as _date

from .models import Account, JournalEntry, MonthClosing
from .models import JournalLine
from . import statements
from .statements import account_balance

# (code, name, type, kind) - created automatically the first time the finance pages are opened.
DEFAULT_CHART = [
    ("1001", "Cash in Hand", "asset", "cash"),
    ("1002", "Bank Account", "asset", "bank"),
    ("1200", "Advances & Deposits Paid", "asset", ""),
    ("2001", "Payable to Vendors", "liability", ""),
    ("2002", "Customer Advances", "liability", ""),
    ("2003", "Security Deposits Held", "liability", ""),
    ("3001", "Society Fund (Opening Balance)", "equity", ""),
    ("4001", "Plot Sales (Booking & Installments)", "income", ""),
    ("4002", "Late Payment Charges", "income", ""),
    ("4003", "Transfer Fees", "income", ""),
    ("4004", "Possession Charges", "income", ""),
    ("4005", "Maintenance Charges", "income", ""),
    ("4009", "Other Income", "income", ""),
    ("5001", "Salaries & Wages", "expense", ""),
    ("5002", "Electricity", "expense", ""),
    ("5003", "Water Supply", "expense", ""),
    ("5004", "Sewerage", "expense", ""),
    ("5005", "Street Lights", "expense", ""),
    ("5006", "Parks & Gardens", "expense", ""),
    ("5007", "Garbage Collection", "expense", ""),
    ("5008", "Repairs & Maintenance", "expense", ""),
    ("5010", "Vendor & Contractor Payments", "expense", ""),
    ("5020", "Office & Administration", "expense", ""),
    ("5030", "Marketing & Advertising", "expense", ""),
    ("5040", "Land & Development Cost", "expense", ""),
    ("5099", "Other Expenses", "expense", ""),
]


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def ensure_chart():
    existing = set(Account.objects.values_list("code", flat=True))
    missing = [Account(code=code, name=name, type=kind_type, kind=kind, is_system=True)
               for code, name, kind_type, kind in DEFAULT_CHART if code not in existing]
    if missing:
        Account.objects.bulk_create(missing)


@transaction.atomic
def post_entry(*, date, memo, lines, voucher=JournalEntry.Voucher.JOURNAL, party="", reference="", user=None,
               source_key="", reversal_of=None, check_active=True):
    """Post one balanced entry. lines = [(account, debit, credit), ...]. Returns the JournalEntry."""
    if source_key:
        existing = JournalEntry.objects.filter(source_key=source_key).first()
        if existing:
            return existing                      # posting the same source twice does nothing
    memo = (memo or "").strip()
    _require(memo, "Write a description for this entry.")
    _require(date <= timezone.localdate(), "The date cannot be in the future.")
    _require(len(lines) >= 2, "An entry needs at least two lines.")
    total_debit = total_credit = 0
    cleaned = []
    for account, debit, credit in lines:
        debit, credit = int(debit), int(credit)
        _require(debit >= 0 and credit >= 0 and (debit > 0) != (credit > 0),
                 "Each line must be either a debit or a credit of more than zero.")
        _require(account.is_active or not check_active, f"Account {account.label} is not active.")
        total_debit += debit
        total_credit += credit
        cleaned.append((account, debit, credit))
    _require(total_debit == total_credit,
             f"Debits (PKR {total_debit:,}) and credits (PKR {total_credit:,}) must be equal.")
    entry = JournalEntry.objects.create(
        date=date, voucher=voucher, memo=memo[:200], party=(party or "").strip()[:150],
        reference=(reference or "").strip()[:80], source_key=source_key, reversal_of=reversal_of, created_by=user)
    JournalLine.objects.bulk_create(
        [JournalLine(entry=entry, account=account, debit=debit, credit=credit) for account, debit, credit in cleaned])
    return entry


def post_voucher(*, kind, date, amount, account, money_account, memo, party="", reference="", user=None):
    """Receipt: money comes in. Payment: money goes out. Transfer: from money_account to account (both cash/bank)."""
    amount = int(amount)
    _require(amount > 0, "The amount must be more than zero.")
    _require(money_account.is_money, "Choose a cash or bank account for this voucher.")
    kinds = Account.Type
    if kind == JournalEntry.Voucher.RECEIPT:
        _require(account.type in (kinds.INCOME, kinds.LIABILITY, kinds.EQUITY),
                 "A receipt must credit an income, liability or equity account.")
        lines = [(money_account, amount, 0), (account, 0, amount)]
    elif kind == JournalEntry.Voucher.PAYMENT:
        _require(account.type in (kinds.EXPENSE, kinds.ASSET, kinds.LIABILITY) and not account.is_money,
                 "A payment must go to an expense, liability or other non-cash asset account. "
                 "Use a transfer to move money between cash and bank.")
        lines = [(account, amount, 0), (money_account, 0, amount)]
    elif kind == JournalEntry.Voucher.TRANSFER:
        _require(account.is_money and account.pk != money_account.pk,
                 "A transfer needs two different cash or bank accounts.")
        lines = [(account, amount, 0), (money_account, 0, amount)]
    else:
        raise ValidationError("Unknown voucher type.")
    return post_entry(date=date, memo=memo, lines=lines, voucher=kind, party=party, reference=reference, user=user)


@transaction.atomic
def reverse_entry(entry, user=None, memo=""):
    """Undo an entry by posting the opposite one. Entries are never deleted."""
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    _require(entry.reversal_of_id is None, "A reversal entry cannot be reversed again.")
    _require(not entry.is_reversed, "This entry has already been reversed.")
    lines = [(line.account, line.credit, line.debit) for line in entry.lines.select_related("account")]
    return post_entry(date=timezone.localdate(), memo=memo.strip() or f"Reversal of {entry.number}", lines=lines,
                      voucher=entry.voucher, party=entry.party, reference=entry.reference, user=user,
                      reversal_of=entry, check_active=False)


def create_account(*, code, name, account_type, kind=""):
    code, name = code.strip().upper(), name.strip()
    _require(code.isalnum() and 2 <= len(code) <= 10, "The code must be 2 to 10 letters or digits.")
    _require(name, "Enter a name for the account.")
    _require(account_type in Account.Type.values, "Choose an account type.")
    _require(kind in ("", *Account.Kind.values), "Unknown cash/bank kind.")
    _require(not kind or account_type == Account.Type.ASSET, "Only an asset account can be a cash or bank account.")
    _require(not Account.objects.filter(code=code).exists(), f"The code {code} is already used.")
    return Account.objects.create(code=code, name=name[:100], type=account_type, kind=kind)


def set_account_active(account, active):
    if not active:
        _require(not account.is_system, "Built-in accounts cannot be deactivated.")
        _require(account_balance(account) == 0, "Only an account with a zero balance can be deactivated.")
    account.is_active = active
    account.save(update_fields=["is_active"])


# ---------- Monthly ledger and month closing ----------

def month_bounds(year, month):
    return _date(year, month, 1), _date(year, month, calendar.monthrange(year, month)[1])


def month_summary(year, month):
    """All the figures of one month as plain numbers (so they can be frozen as JSON)."""
    start, end = month_bounds(year, month)
    cash = statements.daily_cash(start, end)
    pl = statements.profit_and_loss(start, end)
    totals = statements.totals_by_account(date_from=start, date_to=end)
    accounts = []
    for account in Account.objects.order_by("code"):
        debit, credit = totals.get(account.pk, (0, 0))
        opening = account_balance(account, before=start)
        closing = opening + statements.signed(account, debit, credit)
        if debit or credit or opening or closing:
            accounts.append({"code": account.code, "name": account.name, "type": account.get_type_display(),
                             "opening": opening, "debit": debit, "credit": credit, "closing": closing})
    return {"year": year, "month": month, "opening_cash": cash["opening"], "money_in": cash["total_in"],
            "money_out": cash["total_out"], "closing_cash": cash["closing"], "income": pl["total_income"],
            "expense": pl["total_expense"], "net": pl["net"], "accounts": accounts,
            "entries": JournalEntry.objects.filter(date__gte=start, date__lte=end).count()}


@transaction.atomic
def close_month(year, month, user=None, note=""):
    today = timezone.localdate()
    _require(1 <= month <= 12 and 2000 <= year <= 2100, "Choose a valid month.")
    _require((year, month) < (today.year, today.month), "Only a month that has finished can be closed.")
    _require(not MonthClosing.objects.filter(year=year, month=month).exists(), "This month is already closed.")
    return MonthClosing.objects.create(year=year, month=month, snapshot=month_summary(year, month),
                                       note=(note or "").strip()[:200], closed_by=user)


@transaction.atomic
def reopen_month(closing):
    closing.delete()
