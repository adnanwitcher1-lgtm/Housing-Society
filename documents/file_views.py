import os
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required
from audit import services as audit
from sales.models import Customer

from .forms import SocietyDocumentForm
from .models import SocietyDocument

SAFE_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def send_file(field_file, download_name=None, attachment=False):
    """Stream a stored file. Only the four known safe types open in the browser; anything else is a download."""
    if not field_file:
        raise Http404
    try:
        handle = field_file.open("rb")
    except (FileNotFoundError, ValueError):
        raise Http404
    ext = os.path.splitext(field_file.name)[1].lower()
    safe = ext in SAFE_TYPES
    response = FileResponse(handle, content_type=SAFE_TYPES.get(ext, "application/octet-stream"),
                            as_attachment=attachment or not safe,
                            filename=download_name or os.path.basename(field_file.name))
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@module_required("customers_view")
def customer_file(request, pk, kind):
    customer = get_object_or_404(Customer, pk=pk)
    files = {"cnic": customer.cnic_document, "photo": customer.photo, "nominee": customer.nominee_photo,
             "nominee_cnic": customer.nominee_cnic_document}
    if kind not in files:
        raise Http404
    response = send_file(files[kind])
    audit.record("view_file", obj=customer,
                 details={"cnic": "Opened the CNIC document", "photo": "Opened the photograph",
                          "nominee": "Opened the nominee photograph",
                          "nominee_cnic": "Opened the nominee CNIC document"}[kind])
    return response


@module_required("documents_legal")
def legal_list(request):
    today = timezone.localdate()
    show = request.GET.get("show", "")
    category = request.GET.get("category", "")
    query = request.GET.get("q", "").strip()
    docs = SocietyDocument.objects.select_related("uploaded_by").filter(is_archived=(show == "archived"))
    if category in SocietyDocument.Category.values:
        docs = docs.filter(category=category)
    if query:
        docs = docs.filter(Q(title__icontains=query) | Q(notes__icontains=query))
    warn = getattr(settings, "DOCUMENT_EXPIRY_WARNING_DAYS", 60)
    attention = SocietyDocument.objects.filter(is_archived=False, expires_on__lte=today + timedelta(days=warn)).count()
    return render(request, "documents/legal.html", {
        "docs": docs[:200], "show": show, "q": query, "selected_category": category,
        "categories": SocietyDocument.Category.choices, "attention": attention, "warn_days": warn,
    })


@module_required("documents_legal")
def legal_new(request):
    form = SocietyDocumentForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        doc = form.save(commit=False)
        doc.uploaded_by = request.user
        doc.save()
        messages.success(request, f"{doc.title} uploaded.")
        return redirect("documents:legal")
    return render(request, "documents/legal_form.html", {"form": form})


@module_required("documents_legal")
def legal_download(request, pk):
    doc = get_object_or_404(SocietyDocument, pk=pk)
    response = send_file(doc.file, doc.original_name or None, attachment=True)
    audit.record("download", obj=doc, details="Downloaded the file")
    return response


@module_required("documents_legal")
@require_POST
def legal_archive(request, pk):
    doc = get_object_or_404(SocietyDocument, pk=pk)
    doc.is_archived = not doc.is_archived
    doc.archived_at = timezone.now() if doc.is_archived else None
    doc.save(update_fields=["is_archived", "archived_at"])
    messages.success(request, "Document archived." if doc.is_archived else "Document restored.")
    return redirect("documents:legal")