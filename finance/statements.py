"""Read-only calculations on the ledger: balances, trial balance, P&L, balance sheet, cash report, ledger."""
from django.db.models import Sum

from .models import Account, JournalLine


def _sum(qs):
    totals = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    return totals["d"] or 0, totals["c"] or 0


def signed(account, debit, credit):
    """A balance on the account's normal side (debit for assets/expenses, credit for the rest)."""
    return debit - credit if account.normal_side == "debit" else credit - debit


def account_balance(account, *, as_of=None, before=None):
    lines = JournalLine.objects.filter(account=account)
    if as_of:
        lines = lines.filter(entry__date__lte=as_of)
    if before:
        lines = lines.filter(entry__date__lt=before)
    return signed(account, *_sum(lines))


def totals_by_account(*, as_of=None, date_from=None, date_to=None):
    """{account_id: (debit, credit)} for the lines inside the period."""
    lines = JournalLine.objects.all()
    if as_of:
        lines = lines.filter(entry__date__lte=as_of)
    if date_from:
        lines = lines.filter(entry__date__gte=date_from)
    if date_to:
        lines = lines.filter(entry__date__lte=date_to)
    grouped = lines.values("account").order_by().annotate(d=Sum("debit"), c=Sum("credit"))
    return {row["account"]: (row["d"] or 0, row["c"] or 0) for row in grouped}


def trial_balance(as_of):
    """[(account, debit balance, credit balance)] for every account that has activity."""
    totals = totals_by_account(as_of=as_of)
    rows = []
    for account in Account.objects.order_by("code"):
        debit, credit = totals.get(account.pk, (0, 0))
        if not (debit or credit):
            continue
        net = debit - credit
        rows.append((account, net if net > 0 else 0, -net if net < 0 else 0))
    return rows


def profit_and_loss(date_from, date_to):
    totals = totals_by_account(date_from=date_from, date_to=date_to)
    income, expense = [], []
    for account in Account.objects.filter(type__in=[Account.Type.INCOME, Account.Type.EXPENSE]).order_by("code"):
        debit, credit = totals.get(account.pk, (0, 0))
        if debit or credit:
            target = income if account.type == Account.Type.INCOME else expense
            target.append((account, signed(account, debit, credit)))
    total_income = sum(amount for _, amount in income)
    total_expense = sum(amount for _, amount in expense)
    return {"income": income, "expense": expense, "total_income": total_income,
            "total_expense": total_expense, "net": total_income - total_expense}


def balance_sheet(as_of):
    """Assets = liabilities + equity + earnings to date (no year-end closing is needed)."""
    totals = totals_by_account(as_of=as_of)
    groups = {Account.Type.ASSET: [], Account.Type.LIABILITY: [], Account.Type.EQUITY: []}
    earnings = 0
    for account in Account.objects.order_by("code"):
        debit, credit = totals.get(account.pk, (0, 0))
        if not (debit or credit):
            continue
        if account.type in groups:
            groups[account.type].append((account, signed(account, debit, credit)))
        elif account.type == Account.Type.INCOME:
            earnings += credit - debit
        else:
            earnings -= debit - credit
    assets, liabilities, equity = (groups[Account.Type.ASSET], groups[Account.Type.LIABILITY], groups[Account.Type.EQUITY])
    total_liabilities = sum(a for _, a in liabilities)
    total_equity = sum(a for _, a in equity) + earnings
    return {"assets": assets, "liabilities": liabilities, "equity": equity, "earnings": earnings,
            "total_assets": sum(a for _, a in assets), "total_liabilities": total_liabilities,
            "total_equity": total_equity, "liabilities_and_equity": total_liabilities + total_equity}


def daily_cash(date_from, date_to):
    """Money in and out of the cash and bank accounts, day by day. Transfers between them are left out."""
    lines = JournalLine.objects.exclude(account__kind="")
    before_debit, before_credit = _sum(lines.filter(entry__date__lt=date_from))
    opening = before_debit - before_credit
    per_day = (lines.filter(entry__date__gte=date_from, entry__date__lte=date_to)
               .exclude(entry__voucher="transfer")
               .values("entry__date").order_by("entry__date").annotate(d=Sum("debit"), c=Sum("credit")))
    rows, balance, total_in, total_out = [], opening, 0, 0
    for row in per_day:
        money_in, money_out = row["d"] or 0, row["c"] or 0
        rows.append({"date": row["entry__date"], "opening": balance, "money_in": money_in,
                     "money_out": money_out, "closing": balance + money_in - money_out})
        balance += money_in - money_out
        total_in += money_in
        total_out += money_out
    return {"opening": opening, "rows": rows, "closing": balance, "total_in": total_in, "total_out": total_out}


def ledger(account, date_from, date_to):
    opening = account_balance(account, before=date_from)
    lines = (JournalLine.objects.filter(account=account, entry__date__gte=date_from, entry__date__lte=date_to)
             .select_related("entry").order_by("entry__date", "entry_id", "id"))
    rows, running = [], opening
    for line in lines:
        running += (line.debit - line.credit) if account.normal_side == "debit" else (line.credit - line.debit)
        rows.append({"entry": line.entry, "line": line, "running": running})
    return {"opening": opening, "rows": rows, "closing": running}