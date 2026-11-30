from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.permissions import module_required
from sales.models import Booking

from . import pdfs, services
from .models import IssuedDocument

BUILDERS = {"allotment": "build_allotment_pdf", "agreement": "build_agreement_pdf", "noc": "build_noc_pdf"}


def _error(error):
    return " ".join(error.messages)


@module_required("documents_view")
def home(request):
    q = request.GET.get("q", "").strip()
    doc_type = request.GET.get("type", "")
    docs = IssuedDocument.objects.select_related("booking__plot", "issued_by")
    if doc_type in IssuedDocument.Type.values:
        docs = docs.filter(doc_type=doc_type)
    bookings = []
    if q:
        docs = docs.filter(Q(holder_name__icontains=q) | Q(plot_label__icontains=q) | Q(purpose__icontains=q))
        bookings = (Booking.objects.filter(status=Booking.Status.CONFIRMED)
                    .filter(Q(plot__plot_number__icontains=q) | Q(customer__full_name__icontains=q)
                            | Q(customer__cnic__icontains=q))
                    .select_related("customer", "plot")[:20])
    return render(request, "documents/home.html", {
        "docs": docs[:200], "q": q, "selected_type": doc_type, "types": IssuedDocument.Type.choices,
        "bookings": bookings,
    })


@module_required("documents_view")
def booking_documents(request, pk):
    from operations.services import dues_problem

    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase"), pk=pk)
    issued = booking.issued_documents.select_related("issued_by", "revoked_by")
    valid = {d.doc_type: d for d in issued if d.status == IssuedDocument.Status.VALID}
    user = request.user
    return render(request, "documents/booking.html", {
        "b": booking, "issued": issued, "valid": valid,
        "transfers": booking.transfers.filter(status="completed"),
        "possession": booking.possession_requests.filter(status="handed_over").first(),
        "receipts": booking.payments.filter(status="verified").select_related("installment"),
        "noc_problem": dues_problem(booking) if booking.status == Booking.Status.CONFIRMED else "",
        "purposes": __import__("django.conf", fromlist=["settings"]).settings.NOC_PURPOSES,
        "can_issue": user.has_module("documents_issue"), "can_revoke": user.has_module("documents_manage"),
    })


@module_required("documents_view")
@require_POST
def issue(request, pk, doc_type):
    if not request.user.has_module("documents_issue"):
        raise PermissionDenied
    booking = get_object_or_404(Booking, pk=pk)
    try:
        doc = services.issue(booking, doc_type, request.user, request.POST.get("purpose", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{doc.number} issued.")
    return redirect("documents:booking", pk=pk)


@module_required("documents_view")
@require_POST
def revoke(request, pk):
    if not request.user.has_module("documents_manage"):
        raise PermissionDenied
    doc = get_object_or_404(IssuedDocument, pk=pk)
    try:
        services.revoke(doc, request.user, request.POST.get("reason", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{doc.number} revoked.")
    return redirect("documents:booking", pk=doc.booking_id)


@module_required("documents_view")
def pdf(request, pk):
    doc = get_object_or_404(IssuedDocument.objects.select_related(
        "booking__customer", "booking__plot__block__phase__society"), pk=pk)
    verify_url = request.build_absolute_uri(reverse("documents:verify", args=[doc.token]))
    content = getattr(pdfs, BUILDERS[doc.doc_type])(doc, verify_url)
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{doc.number}.pdf"'
    return response


@never_cache
def verify(request, token):
    """Public page the QR code opens. Shows only non-sensitive facts and never the full name."""
    doc = get_object_or_404(IssuedDocument.objects.select_related("booking__plot__block__phase__society"), token=token)
    return render(request, "documents/verify.html", {
        "doc": doc, "society": doc.booking.plot.block.phase.society, "masked_name": services.mask_name(doc.holder_name),
    })