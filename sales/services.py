import calendar
import logging
import re
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit import services as audit
from society.models import Plot

from .models import Booking, Installment, Payment

log = logging.getLogger(__name__)


def _notify(event, obj):
    """Queue a customer message. A messaging problem must never block a booking or a payment."""
    try:
        from notifications import events

        with transaction.atomic():
            getattr(events, event)(obj)
    except Exception:
        log.exception("Could not queue %s notification", event)


def _ledger(event, obj):
    """Post the money to the ledger. A ledger problem must never block a booking or a payment."""
    try:
        from finance import autopost

        with transaction.atomic():
            getattr(autopost, event)(obj)
    except Exception:
        log.exception("Could not post %s to the ledger", event)


def _revoke_documents(booking, reason="Booking cancelled"):
    """Old letters and certificates must stop verifying as valid."""
    try:
        from documents import services as documents

        with transaction.atomic():
            documents.revoke_for_booking(booking, reason)
    except Exception:
        log.exception("Could not revoke the documents of booking %s", booking.pk)


def sync_plot_status(booking):
    """Fully paid = the plot is Sold; money still pending (also after a refund) = Booked."""
    if booking.status != Booking.Status.CONFIRMED:
        return
    plot = Plot._base_manager.get(pk=booking.plot_id)
    wanted = Plot.Status.SOLD if booking.balance <= 0 else Plot.Status.BOOKED
    if plot.status in (Plot.Status.BOOKED, Plot.Status.SOLD) and plot.status != wanted:
        plot.status = wanted
        plot.save(update_fields=["status"])
    cached = booking._state.fields_cache.get("plot")
    if cached is not None:
        cached.status = plot.status


def clean_note_number(value, booking_pk=None) -> str:
    """Tidy a currency note serial and make sure no other file carries it."""
    value = "".join((value or "").split()).upper()
    if not value:
        return ""
    if not re.fullmatch(r"[A-Z0-9/-]{4,20}", value):
        raise ValidationError("Note number mein sirf huroof aur hindse likhein, jaise CLN5652212.")
    other = Booking._base_manager.filter(note_number=value).exclude(pk=booking_pk).first()
    if other:
        raise ValidationError(f"Ye note number pehle se {other.reference} par laga hua hai.")
    return value


@transaction.atomic
def change_plot(booking: Booking, new_plot_id: int, reason: str, user) -> Booking:
    """Move a booking to another plot. Customer, price, payments and vouchers stay as they are."""
    if not user.may_change_plot:
        raise ValidationError("Aap ko plot badalne ki ijazat nahi hai.")
    reason = " ".join((reason or "").split())[:200]
    if not reason:
        raise ValidationError("Plot badalne ki wajah likhein.")
    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    if booking.status != Booking.Status.CONFIRMED:
        raise ValidationError("This booking is cancelled.")
    plots = Plot.objects.select_for_update().select_related("block__phase")
    old = plots.get(pk=booking.plot_id)
    new = plots.filter(pk=new_plot_id).first()
    if new is None or new.pk == old.pk or new.block.phase.society_id != old.block.phase.society_id:
        raise ValidationError("Naya plot chunein.")
    if new.status != Plot.Status.AVAILABLE:
        raise ValidationError(f"Plot {new.plot_number} available nahi hai.")
    if booking.possession_requests.exclude(status="rejected").exists():
        raise ValidationError("Is booking par possession request hai, is liye plot nahi badal sakte.")
    if booking.transfers.exclude(status="rejected").exists():
        raise ValidationError("Is booking par transfer request hai, is liye plot nahi badal sakte.")
    if old.maintenance_bills.filter(customer=booking.customer).exclude(status="waived").exists():
        raise ValidationError("Purane plot par maintenance bill bane hue hain, pehle unhein waive karein.")

    old.status, old.owner_name = Plot.Status.AVAILABLE, ""
    old.save(update_fields=["status", "owner_name"])
    new.status, new.owner_name = Plot.Status.BOOKED, booking.customer.full_name
    new.save(update_fields=["status", "owner_name"])
    booking.plot = new
    booking.save(update_fields=["plot"])
    sync_plot_status(booking)
    _rename_plot_in_ledger(booking, old.plot_number, new.plot_number)
    _revoke_documents(booking, "Plot changed")
    audit.record(
        "update", user=user, obj=booking,
        details=f"Plot changed from {old.plot_number} ({old.block.name}) to {new.plot_number} ({new.block.name}). Reason: {reason}",
        changes=[{"field": "plot", "old": f"{old.plot_number} ({old.block.name})", "new": f"{new.plot_number} ({new.block.name})"}])
    return booking


def _rename_plot_in_ledger(booking, old_number, new_number):
    """Only the wording of the entries changes, never an amount. Closed months are left as they were."""
    from finance.models import JournalEntry

    keys = [f"booking:{booking.pk}"] + [f"payment:{pk}" for pk in booking.payments.values_list("pk", flat=True)]
    ending = f"plot {old_number}"
    for entry in JournalEntry._base_manager.filter(source_key__in=keys):
        if entry.memo.endswith(ending):
            entry.memo = f"{entry.memo[:-len(ending)]}plot {new_number}"
            try:
                entry.save(update_fields=["memo"])
            except ValidationError:
                log.info("Entry %s is in a closed month; memo left unchanged", entry.pk)


def add_months(d: date, months: int) -> date:
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def build_schedule(booking: Booking) -> list:
    """Split the financed amount evenly; the last installment absorbs the rounding."""
    financed = booking.financed_amount
    count = booking.num_installments
    if financed <= 0 or count <= 0:
        return []
    base = financed // count
    rows = []
    for number in range(1, count + 1):
        amount = base if number < count else financed - base * (count - 1)
        rows.append(
            Installment(
                booking=booking,
                number=number,
                due_date=add_months(booking.first_due_date, booking.interval_months * (number - 1)),
                amount=amount,
            )
        )
    Installment.objects.bulk_create(rows)
    return rows


@transaction.atomic
def confirm_booking(booking: Booking) -> Booking:
    plot = Plot.objects.select_for_update().get(pk=booking.plot_id)
    if plot.status != Plot.Status.AVAILABLE:
        raise ValidationError(f"Plot {plot.plot_number} is no longer available.")
    booking.save()
    plot.status = Plot.Status.BOOKED
    plot.owner_name = booking.customer.full_name
    plot.save(update_fields=["status", "owner_name"])
    build_schedule(booking)
    sync_plot_status(booking)
    _notify("booking_confirmed", booking)
    _ledger("booking_confirmed", booking)
    return booking


@transaction.atomic
def cancel_booking(booking: Booking, reason: str = "") -> Booking:
    """Cancel the booking and free the plot. Refunds are handled in the payments module (Day 3)."""
    booking.status = Booking.Status.CANCELLED
    booking.cancelled_at = timezone.now()
    booking.cancel_reason = reason[:255]
    booking.save()
    booking.installments.filter(status=Installment.Status.PENDING).update(status=Installment.Status.CANCELLED)
    plot = booking.plot
    plot.status = Plot.Status.AVAILABLE
    plot.owner_name = ""
    plot.save(update_fields=["status", "owner_name"])
    _revoke_documents(booking)
    return booking


# ---------- Payments (Module 7) ----------

@transaction.atomic
def record_payment(installment: Installment, method: str, reference: str, user) -> Payment:
    """Collect the full amount due (installment + late fee) for one installment."""
    installment = Installment.objects.select_for_update().select_related("booking").get(pk=installment.pk)
    if installment.booking.status != Booking.Status.CONFIRMED:
        raise ValidationError("This booking is cancelled.")
    if installment.status != Installment.Status.PENDING:
        raise ValidationError("This installment is already paid.")
    if installment.payments.filter(status=Payment.Status.PENDING).exists():
        raise ValidationError("A payment for this installment is already waiting for verification.")
    if method not in Payment.Method.values:
        raise ValidationError("Choose a valid payment method.")
    if method != Payment.Method.CASH and not reference.strip():
        raise ValidationError("Enter the reference / transaction / cheque number.")

    payment = Payment.objects.create(
        booking=installment.booking,
        installment=installment,
        amount=installment.amount_due,
        late_fee=installment.late_fee,
        method=method,
        reference=reference.strip()[:80],
        paid_on=timezone.localdate(),
        received_by=user,
    )
    if method in Payment.INSTANT_METHODS:
        payment = verify_payment(payment, user)
    return payment


@transaction.atomic
def record_recovery(booking: Booking, amount: int, method: str, reference: str, user,
                    paid_on=None, with_late_fee: bool = False) -> list:
    """Recovery voucher: any amount, applied to the oldest unpaid installment first.

    Less than the installment leaves the rest pending; more carries on to the next installment.
    """
    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    today = timezone.localdate()
    paid_on = paid_on or today
    if booking.status != Booking.Status.CONFIRMED:
        raise ValidationError("This booking is cancelled.")
    if amount <= 0:
        raise ValidationError("Enter the amount received.")
    if method not in Payment.Method.values:
        raise ValidationError("Choose a valid payment method.")
    if method != Payment.Method.CASH and not reference.strip():
        raise ValidationError("Enter the reference / transaction / cheque number.")
    if paid_on > today:
        raise ValidationError("The payment date cannot be in the future.")

    left, payments = amount, []
    for item in booking.installments.filter(status=Installment.Status.PENDING).order_by("number"):
        if left <= 0:
            break
        waiting = item.payments.filter(status=Payment.Status.PENDING)     # cheques not cleared yet
        open_amount = item.remaining - sum(p.amount - p.late_fee for p in waiting)
        if open_amount <= 0:
            continue
        fee = item.late_fee if with_late_fee and not waiting else 0
        take = min(left, open_amount + fee)
        payments.append(Payment.objects.create(
            booking=booking, installment=item, amount=take, late_fee=min(fee, take), method=method,
            reference=reference.strip()[:80], paid_on=paid_on, received_by=user))
        left -= take
    if left > 0:
        raise ValidationError(f"Only PKR {amount - left:,} is pending in the installments of this booking. "
                              "Enter that amount or less.")

    voucher_no = f"RV-{1000 + payments[0].pk}"
    for index, payment in enumerate(payments):
        payment.voucher_no = voucher_no
        payment.save(update_fields=["voucher_no"])
        if method in Payment.INSTANT_METHODS:
            payments[index] = verify_payment(payment, user)
    return payments


@transaction.atomic
def verify_payment(payment: Payment, user) -> Payment:
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == Payment.Status.VERIFIED:
        return payment
    if payment.status != Payment.Status.PENDING:
        raise ValidationError("Only pending payments can be verified.")
    payment.status = Payment.Status.VERIFIED
    payment.verified_by = user
    payment.verified_at = timezone.now()
    payment.save(update_fields=["status", "verified_by", "verified_at"])

    item = Installment.objects.select_for_update().get(pk=payment.installment_id)
    item.paid_amount += payment.amount - payment.late_fee
    item.late_fee_charged += payment.late_fee
    if item.paid_amount >= item.amount:          # a smaller payment leaves the rest pending
        item.status = Installment.Status.PAID
        item.paid_on = payment.paid_on
    payment.installment = item
    item.save(update_fields=["status", "paid_amount", "paid_on", "late_fee_charged"])
    sync_plot_status(payment.booking)
    _notify("payment_verified", payment)
    _ledger("payment_verified", payment)
    return payment


@transaction.atomic
def reject_payment(payment: Payment, reason: str = "") -> Payment:
    """A pending payment that never cleared (bounced cheque, wrong transaction id): the installment stays due."""
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status != Payment.Status.PENDING:
        raise ValidationError("Only pending payments can be rejected.")
    payment.status = Payment.Status.REFUNDED
    payment.refunded_at = timezone.now()
    payment.refund_reason = (reason or "Rejected: not received")[:255]
    payment.save(update_fields=["status", "refunded_at", "refund_reason"])
    return payment


@transaction.atomic
def refund_payment(payment: Payment, reason: str = "") -> Payment:
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status != Payment.Status.VERIFIED:
        raise ValidationError("Only verified payments can be refunded.")
    payment.status = Payment.Status.REFUNDED
    payment.refunded_at = timezone.now()
    payment.refund_reason = reason[:255]
    payment.save(update_fields=["status", "refunded_at", "refund_reason"])

    item = Installment.objects.select_for_update().get(pk=payment.installment_id)
    item.paid_amount = max(item.paid_amount - (payment.amount - payment.late_fee), 0)
    item.late_fee_charged = max(item.late_fee_charged - payment.late_fee, 0)
    if item.paid_amount < item.amount:
        item.paid_on = None
        if item.booking.status == Booking.Status.CONFIRMED:
            item.status = Installment.Status.PENDING
    payment.installment = item
    item.save(update_fields=["status", "paid_amount", "paid_on", "late_fee_charged"])
    sync_plot_status(payment.booking)
    _ledger("payment_refunded", payment)
    return payment


@transaction.atomic
def save_expense(expense):
    """Save a maintenance expense and post it to the ledger."""
    expense.save()
    _ledger("maintenance_expense", expense)
    return expense