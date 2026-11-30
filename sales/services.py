import calendar
import logging
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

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


def _revoke_documents(booking):
    """A cancelled booking's letters and certificates must stop verifying as valid."""
    try:
        from documents import services as documents

        with transaction.atomic():
            documents.revoke_for_booking(booking, "Booking cancelled")
    except Exception:
        log.exception("Could not revoke the documents of a cancelled booking")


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

    item = payment.installment
    item.status = Installment.Status.PAID
    item.paid_amount = item.amount
    item.paid_on = payment.paid_on
    item.late_fee_charged = payment.late_fee
    item.save(update_fields=["status", "paid_amount", "paid_on", "late_fee_charged"])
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

    item = payment.installment
    if item.booking.status == Booking.Status.CONFIRMED:
        item.status = Installment.Status.PENDING
    item.paid_amount = 0
    item.paid_on = None
    item.late_fee_charged = 0
    item.save(update_fields=["status", "paid_amount", "paid_on", "late_fee_charged"])
    _ledger("payment_refunded", payment)
    return payment


@transaction.atomic
def save_expense(expense):
    """Save a maintenance expense and post it to the ledger."""
    expense.save()
    _ledger("maintenance_expense", expense)
    return expense