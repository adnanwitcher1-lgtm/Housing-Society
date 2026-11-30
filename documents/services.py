"""Business rules for issued documents (Module 15)."""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sales.models import Booking

from .models import IssuedDocument


def mask_name(name):
    """'Muhammad Ali Raza' -> 'Muhammad A. R.' (the public verification page never shows a full name)."""
    parts = (name or "").split()
    if not parts:
        return ""
    return " ".join([parts[0]] + [f"{part[0]}." for part in parts[1:]])


@transaction.atomic
def issue(booking, doc_type, user=None, purpose=""):
    from operations.services import dues_problem

    if doc_type not in IssuedDocument.Type.values:
        raise ValidationError("Unknown document type.")
    booking = Booking.objects.select_for_update().get(pk=booking.pk)
    if booking.status != Booking.Status.CONFIRMED:
        raise ValidationError("Documents are issued only for a confirmed booking.")
    label = IssuedDocument.Type(doc_type).label
    purpose = (purpose or "").strip()
    valid_until = None

    if doc_type in IssuedDocument.SINGLE:
        existing = booking.issued_documents.filter(doc_type=doc_type, status=IssuedDocument.Status.VALID).first()
        if existing:
            raise ValidationError(f"A valid {label.lower()} already exists ({existing.number}). "
                                  "Revoke it first to issue a new one.")
        purpose = ""
    else:
        if not purpose:
            raise ValidationError("Enter the purpose of the certificate.")
        if len(purpose) > 120:
            raise ValidationError("Keep the purpose under 120 characters.")
        problem = dues_problem(booking)
        if problem:
            raise ValidationError(f"A no objection certificate cannot be issued: {problem}")
        valid_until = timezone.localdate() + timedelta(days=getattr(settings, "NOC_VALIDITY_DAYS", 30))

    plot = booking.plot
    return IssuedDocument.objects.create(
        booking=booking, doc_type=doc_type, purpose=purpose, valid_until=valid_until, issued_by=user,
        holder_name=booking.customer.full_name[:150],
        plot_label=f"{plot.plot_number} ({plot.size_label}), {plot.block.phase.name} - {plot.block.name}"[:150])


@transaction.atomic
def revoke(doc, user=None, reason=""):
    doc = IssuedDocument.objects.select_for_update().get(pk=doc.pk)
    if doc.status != IssuedDocument.Status.VALID:
        raise ValidationError("This document has already been revoked.")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for revoking the document.")
    doc.status = IssuedDocument.Status.REVOKED
    doc.revoked_at = timezone.now()
    doc.revoked_by = user
    doc.revoke_reason = reason[:255]
    doc.save(update_fields=["status", "revoked_at", "revoked_by", "revoke_reason"])
    return doc


def revoke_for_booking(booking, reason):
    """Used when a booking is cancelled: none of its documents may keep verifying as valid."""
    count = 0
    for doc in booking.issued_documents.filter(status=IssuedDocument.Status.VALID):
        revoke(doc, None, reason)
        count += 1
    return count