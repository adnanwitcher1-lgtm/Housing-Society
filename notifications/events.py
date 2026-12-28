from django.conf import settings

from society.models import Society

from . import services
from .models import Notification


def _society(customer=None):
    from society.scope import current_society

    society = getattr(customer, "society", None) or current_society()
    return society.name if society else "Malik Lal Din Azafi Abadi"


def _money(amount):
    return f"PKR {int(amount):,}"


def booking_confirmed(booking):
    c = booking.customer
    body = (f"Dear {c.full_name}, your booking {booking.reference} for plot {booking.plot.plot_number} is confirmed. "
            f"Net price {_money(booking.net_price)}, paid so far {_money(booking.initial_paid)}. "
            f"{booking.num_installments} installments start on {booking.first_due_date:%d %b %Y}. - {_society(c)}")
    return services.queue(c, Notification.Kind.BOOKING, f"Booking {booking.reference} confirmed", body,
                          dedupe_key=f"booking:{booking.pk}")


def payment_verified(payment):
    b = payment.booking
    c = b.customer
    body = (f"Dear {c.full_name}, we received {_money(payment.amount)} for installment #{payment.installment.number} "
            f"of plot {b.plot.plot_number} ({b.reference}). Receipt no. {payment.receipt_no}. Thank you. - {_society(c)}")
    return services.queue(c, Notification.Kind.PAYMENT, f"Payment received {payment.receipt_no}", body,
                          dedupe_key=f"payment:{payment.pk}")


def installment_reminder(inst, offset):
    b = inst.booking
    c = b.customer
    due = f"{inst.due_date:%d %b %Y}"
    plot = f"plot {b.plot.plot_number} ({b.reference})"
    if offset < 0:
        kind = Notification.Kind.REMINDER
        body = (f"Dear {c.full_name}, a gentle reminder: installment #{inst.number} of {_money(inst.amount - inst.paid_amount)} for {plot} "
                f"is due on {due}. Please pay on time to avoid a late fee of {_money(settings.LATE_FEE_FLAT)}. - {_society(c)}")
    elif offset == 0:
        kind = Notification.Kind.REMINDER
        body = (f"Dear {c.full_name}, installment #{inst.number} of {_money(inst.amount - inst.paid_amount)} for {plot} "
                f"is due today ({due}). Please pay today to avoid a late fee. - {_society(c)}")
    else:
        kind = Notification.Kind.OVERDUE
        body = (f"Dear {c.full_name}, installment #{inst.number} for {plot} was due on {due} and is now "
                f"{offset} day(s) overdue. Amount payable including late fee: {_money(inst.amount_due)}. "
                f"Please pay at the earliest. - {_society(c)}")
    return services.queue(c, kind, f"Installment #{inst.number} - {b.reference}", body,
                          dedupe_key=f"inst:{inst.pk}:{offset}")


def possession_approved(req):
    b = req.booking
    c = b.customer
    body = (f"Dear {c.full_name}, your possession request for plot {b.plot.plot_number} ({b.reference}) is approved. "
            f"Please visit the society office to collect possession. - {_society(c)}")
    return services.queue(c, Notification.Kind.GENERAL, f"Possession approved {req.reference}", body,
                          dedupe_key=f"possession-approved:{req.pk}")


def possession_handed_over(req):
    b = req.booking
    c = b.customer
    body = (f"Dear {c.full_name}, possession of plot {b.plot.plot_number} ({b.reference}) was handed over on "
            f"{req.possession_date:%d %b %Y}. Possession letter no. {req.letter_no}. Thank you. - {_society(c)}")
    return services.queue(c, Notification.Kind.GENERAL, f"Possession handed over {req.reference}", body,
                          dedupe_key=f"possession-handover:{req.pk}")


def maintenance_bill(bill):
    c = bill.customer
    body = (f"Dear {c.full_name}, your maintenance bill {bill.reference} for plot {bill.plot.plot_number} "
            f"({bill.month_label}) is {_money(bill.amount)}, due on {bill.due_date:%d %b %Y}. - {_society(c)}")
    return services.queue(c, Notification.Kind.GENERAL, f"Maintenance bill {bill.reference}", body,
                          dedupe_key=f"mbill:{bill.pk}")


def maintenance_paid(bill):
    c = bill.customer
    body = (f"Dear {c.full_name}, we received {_money(bill.amount)} towards maintenance bill {bill.reference} "
            f"(plot {bill.plot.plot_number}, {bill.month_label}). Thank you. - {_society(c)}")
    return services.queue(c, Notification.Kind.GENERAL, f"Maintenance payment {bill.reference}", body,
                          dedupe_key=f"mpaid:{bill.pk}")