"""Automatic ledger postings. The books are kept on a cash basis: money becomes income when it is received."""
from django.conf import settings
from django.db import transaction
from django.db.models import CharField, Q, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from . import services
from .models import Account, JournalEntry

CASH, BANK = "1001", "1002"
SALARIES = "5001"
SALES, LATE, TRANSFER_FEE, POSSESSION, MAINTENANCE = "4001", "4002", "4003", "4004", "4005"
EXPENSE_ACCOUNTS = {"electricity": "5002", "water": "5003", "sewerage": "5004", "street_lights": "5005",
                    "parks": "5006", "garbage": "5007", "repairs": "5008", "other": "5099"}


def _account(code):
    try:
        return Account.objects.get(code=code)
    except Account.DoesNotExist:
        services.ensure_chart()
        return Account.objects.get(code=code)


def money_account_for(method):
    """Cash goes to Cash in Hand; bank transfer, cheque and online payments go to the Bank Account."""
    return _account(CASH if method == "cash" else BANK)


def _receipt(*, key, day, memo, party, reference, money, credits):
    credits = [(account, amount) for account, amount in credits if amount > 0]
    total = sum(amount for _, amount in credits)
    if total <= 0:
        return None
    lines = [(money, total, 0)] + [(account, 0, amount) for account, amount in credits]
    return services.post_entry(date=min(day, timezone.localdate()), memo=memo, lines=lines,
                               voucher=JournalEntry.Voucher.AUTO, party=party, reference=reference, source_key=key)


def booking_confirmed(booking):
    return _receipt(
        key=f"booking:{booking.pk}", day=booking.booking_date,
        memo=f"Booking {booking.reference}: booking amount and down payment, plot {booking.plot.plot_number}",
        party=booking.customer.full_name, reference=booking.reference,
        money=_account(getattr(settings, "FINANCE_BOOKING_MONEY_ACCOUNT", CASH)),
        credits=[(_account(SALES), booking.initial_paid)])


def payment_day(payment):
    """The day the money reached us: the verification day (a cheque is only money once it clears)."""
    if payment.verified_at and payment.method not in payment.INSTANT_METHODS:
        return timezone.localtime(payment.verified_at).date()
    return payment.paid_on


def payment_verified(payment):
    booking = payment.booking
    return _receipt(
        key=f"payment:{payment.pk}", day=payment_day(payment),
        memo=f"Installment #{payment.installment.number} of {booking.reference}, plot {booking.plot.plot_number}",
        party=booking.customer.full_name, reference=payment.receipt_no, money=money_account_for(payment.method),
        credits=[(_account(SALES), payment.amount - payment.late_fee), (_account(LATE), payment.late_fee)])


def payment_refunded(payment):
    original = JournalEntry.objects.filter(source_key=f"payment:{payment.pk}").first()
    if not original or original.is_reversed:
        return None                       # never posted (for example a rejected cheque), or already reversed
    reason = f": {payment.refund_reason}" if payment.refund_reason else ""
    return services.reverse_entry(original, memo=f"Refund of {payment.receipt_no}{reason}")


def maintenance_paid(bill):
    return _receipt(
        key=f"mbill:{bill.pk}", day=bill.paid_on or timezone.localdate(),
        memo=f"Maintenance {bill.reference}, plot {bill.plot.plot_number} ({bill.month_label})",
        party=bill.customer.full_name, reference=bill.reference, money=money_account_for(bill.method),
        credits=[(_account(MAINTENANCE), bill.amount)])


def maintenance_expense(expense):
    account = _account(EXPENSE_ACCOUNTS.get(expense.category, "5099"))
    money = _account(getattr(settings, "FINANCE_EXPENSE_MONEY_ACCOUNT", CASH))
    return services.post_entry(
        date=min(expense.spent_on, timezone.localdate()),
        memo=f"{expense.get_category_display()}: {expense.description}",
        lines=[(account, expense.amount, 0), (money, 0, expense.amount)],
        voucher=JournalEntry.Voucher.AUTO, party=expense.vendor, reference=expense.reference,
        source_key=f"mexp:{expense.pk}")


def transfer_fee(transfer):
    return _receipt(
        key=f"transfer:{transfer.pk}", day=transfer.fee_paid_on or timezone.localdate(),
        memo=f"Transfer fee {transfer.reference}, plot {transfer.booking.plot.plot_number}",
        party=transfer.new_owner_name, reference=transfer.fee_reference or transfer.reference,
        money=money_account_for(transfer.fee_method), credits=[(_account(TRANSFER_FEE), transfer.fee_amount)])


def possession_charges(req):
    return _receipt(
        key=f"possession:{req.pk}", day=req.charges_paid_on or timezone.localdate(),
        memo=f"Possession charges {req.reference}, plot {req.booking.plot.plot_number}",
        party=req.booking.customer.full_name, reference=req.charges_reference or req.reference,
        money=money_account_for(req.charges_method), credits=[(_account(POSSESSION), req.charges_amount)])


def salary_paid(slip):
    if slip.net_pay <= 0:
        return None
    employee = slip.employee
    today = timezone.localdate()
    return services.post_entry(
        date=min(slip.paid_on or today, today),
        memo=f"Salary {slip.month_label}: {employee.full_name} ({employee.code})",
        lines=[(_account(SALARIES), slip.net_pay, 0), (money_account_for(slip.method), 0, slip.net_pay)],
        voucher=JournalEntry.Voucher.AUTO, party=employee.full_name,
        reference=slip.payment_reference or slip.reference, source_key=f"salary:{slip.pk}")


# ---------- Catching up: records that are not in the ledger yet ----------

def _sources():
    from operations.models import MaintenanceBill, MaintenanceExpense, PossessionRequest, PropertyTransfer
    from sales.models import Booking, Payment
    from staff.models import Payslip

    return [
        ("booking", booking_confirmed,
         Booking.objects.filter(status="confirmed").filter(Q(booking_amount__gt=0) | Q(down_payment__gt=0))
         .select_related("customer", "plot")),
        ("payment", payment_verified,
         Payment.objects.filter(status="verified").select_related("booking__customer", "booking__plot", "installment")),
        ("mbill", maintenance_paid, MaintenanceBill.objects.filter(status="paid").select_related("plot", "customer")),
        ("mexp", maintenance_expense, MaintenanceExpense.objects.all()),
        ("transfer", transfer_fee,
         PropertyTransfer.objects.filter(fee_paid_on__isnull=False, fee_amount__gt=0).select_related("booking__plot")),
        ("possession", possession_charges,
         PossessionRequest.objects.exclude(charges_method="").filter(charges_amount__gt=0)
         .select_related("booking__plot", "booking__customer")),
        ("salary", salary_paid, Payslip.objects.filter(status="paid", net_pay__gt=0).select_related("employee")),
    ]


def _unposted(qs, prefix):
    posted = JournalEntry.objects.exclude(source_key="").values("source_key")
    keyed = qs.annotate(_key=Concat(Value(f"{prefix}:"), Cast("pk", CharField()), output_field=CharField()))
    return keyed.exclude(_key__in=posted)


def missing_count():
    return sum(_unposted(qs, prefix).count() for prefix, _, qs in _sources())


def post_missing(dry_run=False):
    """Post every collected record that has no ledger entry. Safe to run twice."""
    pending = posted = 0
    failed = []
    for prefix, func, qs in _sources():
        rows = _unposted(qs, prefix)
        if dry_run:
            pending += rows.count()
            continue
        for obj in list(rows):
            pending += 1
            try:
                with transaction.atomic():
                    func(obj)
                posted += 1
            except Exception as exc:
                failed.append((f"{prefix}:{obj.pk}", str(exc)))
    return {"pending": pending, "posted": posted, "failed": failed}