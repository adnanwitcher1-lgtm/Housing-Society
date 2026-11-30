"""Business rules for complaints, gate log, property transfers, possession and maintenance."""
import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sales.models import Booking, Customer, Installment, Payment, cnic_validator
from society.models import Plot

from .models import (
    Complaint, ComplaintUpdate, GatePass, MaintenanceBill,
    PossessionRequest, PropertyTransfer, Visitor
)

log = logging.getLogger(__name__)


def _ledger(event, obj):
    """Post the money to the ledger. A ledger problem must never block the workflow."""
    try:
        from finance import autopost

        with transaction.atomic():
            getattr(autopost, event)(obj)
    except Exception:
        log.exception("Could not post %s to the ledger", event)


# ---------- Complaints ----------

def update_complaint(
    complaint, user, *, status=None, assigned_to=None,
    set_assignee=False, priority=None, remarks=None
):
    """Apply changes to a ticket and write one history line per change."""
    notes = []
    status_before = complaint.status

    if status and status != complaint.status:
        old = complaint.get_status_display()
        complaint.status = status
        complaint.resolved_at = timezone.now() if status == Complaint.Status.RESOLVED else None
        notes.append(f"Status: {old} -> {complaint.get_status_display()}")

    if set_assignee and assigned_to != complaint.assigned_to:
        complaint.assigned_to = assigned_to
        who = (assigned_to.get_full_name() or assigned_to.username) if assigned_to else "nobody"
        notes.append(f"Assigned to {who}")

        if assigned_to and complaint.status == Complaint.Status.PENDING and status in (None, status_before):
            complaint.status = Complaint.Status.IN_PROGRESS
            notes.append("Status: Pending -> In-Progress")

    if priority and priority != complaint.priority:
        complaint.priority = priority
        notes.append(f"Priority set to {complaint.get_priority_display()}")

    if remarks is not None and remarks.strip() != complaint.remarks.strip():
        complaint.remarks = remarks.strip()
        if complaint.remarks:
            notes.append(f"Remarks: {complaint.remarks[:200]}")

    if not notes:
        return False

    with transaction.atomic():
        complaint.save()
        ComplaintUpdate.objects.bulk_create([
            ComplaintUpdate(complaint=complaint, user=user, note=n)
            for n in notes
        ])

    return True


# ---------- Gate log ----------

def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def pass_enter(gate_pass):
    _require(
        gate_pass.status == GatePass.Status.EXPECTED,
        "This pass is not waiting at the gate."
    )
    _require(
        gate_pass.visit_date == timezone.localdate(),
        f"This pass is for {gate_pass.visit_date:%d %b %Y}, not today."
    )
    gate_pass.status = GatePass.Status.INSIDE
    gate_pass.entered_at = timezone.now()
    gate_pass.save(update_fields=["status", "entered_at"])


def pass_exit(gate_pass):
    _require(gate_pass.status == GatePass.Status.INSIDE, "This guest is not inside.")
    gate_pass.status = GatePass.Status.EXITED
    gate_pass.exited_at = timezone.now()
    gate_pass.save(update_fields=["status", "exited_at"])


def pass_cancel(gate_pass):
    _require(
        gate_pass.status == GatePass.Status.EXPECTED,
        "Only an expected pass can be cancelled."
    )
    gate_pass.status = GatePass.Status.CANCELLED
    gate_pass.save(update_fields=["status"])


def visitor_decide(visitor, approve: bool):
    _require(visitor.status == Visitor.Status.WAITING, "This visitor is not waiting for approval.")
    visitor.status = Visitor.Status.APPROVED if approve else Visitor.Status.DENIED
    visitor.save(update_fields=["status"])


def visitor_enter(visitor):
    _require(
        visitor.status == Visitor.Status.APPROVED,
        "The resident has not approved this visitor yet."
    )
    visitor.status = Visitor.Status.INSIDE
    visitor.entered_at = timezone.now()
    visitor.save(update_fields=["status", "entered_at"])


def visitor_exit(visitor):
    _require(visitor.status == Visitor.Status.INSIDE, "This visitor is not inside.")
    visitor.status = Visitor.Status.EXITED
    visitor.exited_at = timezone.now()
    visitor.save(update_fields=["status", "exited_at"])


# ---------- Property transfer (Module 8) ----------

def transfer_fee_for(booking) -> int:
    """Transfer fee = TRANSFER_FEE_PERCENT (default 2%) of the booking's net price. Confirm the real rule with the client."""
    percent = getattr(settings, "TRANSFER_FEE_PERCENT", 2)
    return round(booking.net_price * percent / 100)


@transaction.atomic
def create_transfer(
    booking, *, new_owner_name, new_owner_cnic,
    new_owner_phone, new_owner_address="", reason="", user=None
):
    booking = Booking.objects.select_for_update().get(pk=booking.pk)

    _require(
        booking.status == Booking.Status.CONFIRMED,
        "Only a confirmed booking can be transferred."
    )
    _require(
        not booking.transfers.filter(
            status__in=PropertyTransfer.STAGE_ORDER[:-1]
        ).exists(),
        "This plot already has a transfer in progress."
    )
    _require(
        new_owner_cnic != booking.customer.cnic,
        "The new owner's CNIC is the same as the current owner's."
    )

    return PropertyTransfer.objects.create(
        booking=booking,
        from_customer=booking.customer,
        new_owner_name=new_owner_name,
        new_owner_cnic=new_owner_cnic,
        new_owner_phone=new_owner_phone,
        new_owner_address=new_owner_address,
        reason=reason,
        fee_amount=transfer_fee_for(booking),
        requested_by=user,
    )


def dues_problem(booking):
    """Return a text describing what blocks the transfer, or '' when all dues are clear."""
    today = timezone.localdate()
    overdue = list(
        booking.installments.filter(
            status=Installment.Status.PENDING,
            due_date__lt=today
        )
    )

    if overdue:
        total = sum(i.amount_due for i in overdue)
        return f"{len(overdue)} overdue installment(s) must be paid first (PKR {total:,} including late fees)."

    waiting = booking.payments.filter(status=Payment.Status.PENDING).count()

    if waiting:
        return f"{waiting} payment(s) are still waiting for the accountant to verify."

    return ""


def _stage(transfer, *expected):
    _require(
        transfer.status in expected,
        f"This step is not available while the transfer is '{transfer.get_status_display()}'."
    )


def clear_dues(transfer):
    _stage(transfer, PropertyTransfer.Stage.REQUESTED)

    problem = dues_problem(transfer.booking)
    _require(not problem, problem)

    transfer.status = PropertyTransfer.Stage.DUES_CLEARED
    transfer.dues_cleared_at = timezone.now()
    transfer.save(update_fields=["status", "dues_cleared_at"])


# Stage 3: Record transfer fee and post it to the ledger
def record_fee(transfer, method, reference=""):
    _stage(transfer, PropertyTransfer.Stage.DUES_CLEARED)

    _require(
        method in PropertyTransfer.FeeMethod.values,
        "Choose how the fee was paid."
    )

    transfer.fee_method = method
    transfer.fee_reference = reference.strip()
    transfer.fee_paid_on = timezone.localdate()
    transfer.status = PropertyTransfer.Stage.FEE_PAID

    transfer.save(
        update_fields=[
            "fee_method",
            "fee_reference",
            "fee_paid_on",
            "status",
        ]
    )

    _ledger("transfer_fee", transfer)


def approve_transfer(transfer, user):
    _stage(transfer, PropertyTransfer.Stage.FEE_PAID)

    problem = dues_problem(transfer.booking)  # dues may have changed since stage 2
    _require(not problem, problem)

    transfer.status = PropertyTransfer.Stage.APPROVED
    transfer.approved_by = user
    transfer.approved_at = timezone.now()

    transfer.save(update_fields=["status", "approved_by", "approved_at"])


def reject_transfer(transfer, reason=""):
    _require(transfer.is_open, "This transfer is already closed.")

    transfer.status = PropertyTransfer.Stage.REJECTED
    transfer.reject_reason = reason.strip()[:255]

    transfer.save(update_fields=["status", "reject_reason"])


# Stage 5: Complete the ownership transfer (no fee ledger posting here)
@transaction.atomic
def complete_transfer(transfer):
    """Stage 5: move the booking to the new owner. The transfer letter is then available."""
    transfer = PropertyTransfer.objects.select_for_update().get(pk=transfer.pk)

    _stage(transfer, PropertyTransfer.Stage.APPROVED)

    new_owner, _ = Customer.objects.get_or_create(
        cnic=transfer.new_owner_cnic,
        defaults={
            "full_name": transfer.new_owner_name,
            "phone": transfer.new_owner_phone,
            "address": transfer.new_owner_address,
        },
    )

    booking = transfer.booking
    booking.customer = new_owner
    booking.save(update_fields=["customer"])

    plot = Plot.objects.get(pk=booking.plot_id)
    plot.owner_name = new_owner.full_name
    plot.save(update_fields=["owner_name"])

    transfer.to_customer = new_owner
    transfer.status = PropertyTransfer.Stage.COMPLETED
    transfer.completed_at = timezone.now()

    transfer.save(
        update_fields=["to_customer", "status", "completed_at"]
    )

    return transfer


# ---------- Possession (Module 9) ----------

def _notify(event, obj):
    """Queue a customer message. A messaging problem must never block the workflow."""
    try:
        from notifications import events

        with transaction.atomic():
            getattr(events, event)(obj)

    except Exception:
        log.exception("Could not queue %s notification", event)


def possession_charges_for(booking) -> int:
    """Possession charges = POSSESSION_CHARGE_PER_MARLA x plot size. Confirm the real rule with the client."""
    per_marla = getattr(settings, "POSSESSION_CHARGE_PER_MARLA", 0)
    return round(booking.plot.size_marla * per_marla)


@transaction.atomic
def create_possession(booking, *, user=None):
    booking = Booking.objects.select_for_update().get(pk=booking.pk)

    _require(
        booking.status == Booking.Status.CONFIRMED,
        "Only a confirmed booking can be handed over."
    )
    _require(
        booking.plot.possession_status != Plot.Possession.POSSESSED,
        "Possession of this plot has already been given."
    )
    _require(
        not booking.possession_requests.filter(
            status__in=PossessionRequest.STAGE_ORDER[:-1]
        ).exists(),
        "This plot already has a possession request in progress."
    )
    _require(
        not booking.transfers.filter(
            status__in=PropertyTransfer.STAGE_ORDER[:-1]
        ).exists(),
        "Finish the property transfer first."
    )

    return PossessionRequest.objects.create(
        booking=booking,
        charges_amount=possession_charges_for(booking),
        requested_by=user
    )


def possession_dues_problem(booking):
    """Text describing what blocks possession, or '' when the plot is fully paid and nothing is pending."""
    problem = dues_problem(booking)

    if problem:
        return problem

    if booking.balance > 0:
        return f"The plot must be fully paid before possession. Balance: PKR {booking.balance:,}."

    return ""


def _pstage(req, *expected):
    _require(
        req.status in expected,
        f"This step is not available while the request is '{req.get_status_display()}'."
    )


def possession_clear_dues(req):
    _pstage(req, PossessionRequest.Stage.REQUESTED)

    problem = possession_dues_problem(req.booking)
    _require(not problem, problem)

    req.status = PossessionRequest.Stage.DUES_CLEARED
    req.dues_cleared_at = timezone.now()

    req.save(update_fields=["status", "dues_cleared_at"])


def possession_inspect(req, user, passed, remarks=""):
    """Record a site inspection. A failed inspection keeps the request at this stage. Returns True if passed."""
    _pstage(req, PossessionRequest.Stage.DUES_CLEARED)

    remarks = remarks.strip()[:300]
    _require(passed or remarks, "Write what failed the inspection.")

    req.inspected_by = user
    req.inspected_on = timezone.localdate()
    req.inspection_remarks = remarks if passed else f"FAILED: {remarks}"

    fields = ["inspected_by", "inspected_on", "inspection_remarks"]
    auto_paid = False

    if passed:
        req.status = PossessionRequest.Stage.INSPECTED
        fields.append("status")

        if req.charges_amount == 0:
            req.status = PossessionRequest.Stage.CHARGES_PAID
            req.charges_paid_on = timezone.localdate()
            fields.append("charges_paid_on")
            auto_paid = True

    req.save(update_fields=fields)

    if auto_paid:
        _ledger("possession_charges", req)

    return passed


def possession_record_charges(req, method, reference=""):
    _pstage(req, PossessionRequest.Stage.INSPECTED)

    _require(
        method in PossessionRequest.ChargeMethod.values,
        "Choose how the charges were paid."
    )

    req.charges_method = method
    req.charges_reference = reference.strip()
    req.charges_paid_on = timezone.localdate()
    req.status = PossessionRequest.Stage.CHARGES_PAID

    req.save(
        update_fields=[
            "charges_method",
            "charges_reference",
            "charges_paid_on",
            "status",
        ]
    )

    _ledger("possession_charges", req)


def possession_approve(req, user):
    _pstage(req, PossessionRequest.Stage.CHARGES_PAID)

    problem = possession_dues_problem(req.booking)  # dues may have changed since stage 2
    _require(not problem, problem)

    req.status = PossessionRequest.Stage.APPROVED
    req.approved_by = user
    req.approved_at = timezone.now()

    req.save(update_fields=["status", "approved_by", "approved_at"])

    _notify("possession_approved", req)


def possession_reject(req, reason=""):
    _require(req.is_open, "This request is already closed.")

    req.status = PossessionRequest.Stage.REJECTED
    req.reject_reason = reason.strip()[:255]

    req.save(update_fields=["status", "reject_reason"])


@transaction.atomic
def possession_hand_over(
    req, user, *, received_by_name, received_by_cnic="",
    possession_date=None, notes=""
):
    """Final stage: record the handover, mark the plot as possessed. The possession letter is then available."""
    req = PossessionRequest.objects.select_for_update().get(pk=req.pk)

    _pstage(req, PossessionRequest.Stage.APPROVED)

    name = received_by_name.strip()
    _require(name, "Enter the name of the person who received the plot.")

    day = possession_date or timezone.localdate()
    _require(day <= timezone.localdate(), "The possession date cannot be in the future.")

    received_by_cnic = received_by_cnic.strip()

    if received_by_cnic:
        cnic_validator(received_by_cnic)

    plot = Plot.objects.select_for_update().get(pk=req.booking.plot_id)
    plot.possession_status = Plot.Possession.POSSESSED
    plot.save(update_fields=["possession_status"])

    req.received_by_name = name[:150]
    req.received_by_cnic = received_by_cnic
    req.possession_date = day
    req.handover_notes = notes.strip()[:300]
    req.handed_over_by = user
    req.handed_over_at = timezone.now()
    req.status = PossessionRequest.Stage.HANDED_OVER

    req.save()

    _notify("possession_handed_over", req)

    return req


# ---------- Maintenance billing (Module 10) ----------

def maintenance_amount_for(plot) -> int:
    """Monthly maintenance = plot size x the rate for its category (MAINTENANCE_RATE_PER_MARLA). Confirm with the client."""
    rates = getattr(settings, "MAINTENANCE_RATE_PER_MARLA", {})
    return round(plot.size_marla * rates.get(plot.category, 0))


def generate_maintenance_bills(period):
    """Bill every handed-over plot for one month. Safe to run twice: a plot is billed once per month."""
    today = timezone.localdate()
    period = period.replace(day=1)

    _require(period <= today.replace(day=1), "You cannot bill a future month.")

    due_date = period.replace(
        day=min(getattr(settings, "MAINTENANCE_DUE_DAY", 10), 28)
    )

    created = existing = skipped = 0

    for plot in Plot.objects.filter(
        possession_status=Plot.Possession.POSSESSED
    ).select_related("block__phase"):

        booking = plot.bookings.filter(
            status=Booking.Status.CONFIRMED
        ).select_related("customer").order_by("-created_at").first()

        amount = maintenance_amount_for(plot)

        handover = (
            PossessionRequest.objects.filter(
                booking__plot=plot,
                status=PossessionRequest.Stage.HANDED_OVER
            ).order_by("-handed_over_at").first()
        )

        before_possession = bool(
            handover and handover.possession_date
            and handover.possession_date.replace(day=1) > period
        )

        if not booking or amount <= 0 or before_possession:
            skipped += 1
            continue

        with transaction.atomic():
            bill, is_new = MaintenanceBill.objects.get_or_create(
                plot=plot,
                period=period,
                defaults={
                    "customer": booking.customer,
                    "amount": amount,
                    "due_date": due_date,
                }
            )

        if is_new:
            created += 1
            _notify("maintenance_bill", bill)
        else:
            existing += 1

    return {"created": created, "existing": existing, "skipped": skipped}


@transaction.atomic
def pay_maintenance_bill(bill, method, reference="", user=None):
    bill = MaintenanceBill.objects.select_for_update().get(pk=bill.pk)

    _require(
        bill.status == MaintenanceBill.Status.UNPAID,
        "This bill is not waiting for payment."
    )
    _require(method in MaintenanceBill.Method.values, "Choose how the bill was paid.")

    bill.status = MaintenanceBill.Status.PAID
    bill.method = method
    bill.payment_reference = reference.strip()[:80]
    bill.paid_on = timezone.localdate()
    bill.received_by = user

    bill.save(
        update_fields=[
            "status", "method", "payment_reference",
            "paid_on", "received_by"
        ]
    )

    _notify("maintenance_paid", bill)
    _ledger("maintenance_paid", bill)

    return bill


@transaction.atomic
def waive_maintenance_bill(bill, reason=""):
    bill = MaintenanceBill.objects.select_for_update().get(pk=bill.pk)

    _require(
        bill.status == MaintenanceBill.Status.UNPAID,
        "Only an unpaid bill can be waived."
    )
    _require(reason.strip(), "Give a reason for waiving the bill.")

    bill.status = MaintenanceBill.Status.WAIVED
    bill.waive_reason = reason.strip()[:255]

    bill.save(update_fields=["status", "waive_reason"])

    return bill


@transaction.atomic
def save_expense(expense):
    """Save a maintenance expense and post it to the ledger."""
    expense.save()
    _ledger("maintenance_expense", expense)
    return expense