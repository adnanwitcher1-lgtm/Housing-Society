from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import autopost, services, statements
from .forms import AccountForm, VoucherForm
from .models import Account, JournalEntry, MonthClosing


def _error(error):
    return " ".join(error.messages)


def _day(value, default):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return default


@module_required("finance_view")
def home(request):
    services.ensure_chart()
    today = timezone.localdate()
    money_accounts = [(a, statements.account_balance(a))
                      for a in Account.objects.exclude(kind="").filter(is_active=True)]
    recent = JournalEntry.objects.select_related("created_by").prefetch_related("lines")[:15]
    return render(request, "finance/home.html", {
        "money_accounts": money_accounts, "total_money": sum(b for _, b in money_accounts),
        "pl": statements.profit_and_loss(today.replace(day=1), today), "month_label": today.strftime("%B %Y"),
        "recent": recent, "unposted": autopost.missing_count(), "can_post": request.user.has_module("finance_post"),
    })


@module_required("finance_post")
def voucher_new(request):
    services.ensure_chart()
    form = VoucherForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            entry = services.post_voucher(
                kind=d["kind"], date=d["date"], amount=d["amount"], account=d["account"],
                money_account=d["money_account"], memo=d["memo"], party=d["party"], reference=d["reference"],
                user=request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{entry.number} posted.")
            return redirect("finance:entry", pk=entry.pk)
    return render(request, "finance/voucher_form.html", {"form": form})


@module_required("finance_view")
def entries(request):
    d_from = _day(request.GET.get("from"), None)
    d_to = _day(request.GET.get("to"), None)
    query = request.GET.get("q", "").strip()
    account_id = request.GET.get("account", "")
    qs = JournalEntry.objects.prefetch_related("lines")
    if d_from:
        qs = qs.filter(date__gte=d_from)
    if d_to:
        qs = qs.filter(date__lte=d_to)
    if query:
        qs = qs.filter(Q(memo__icontains=query) | Q(party__icontains=query) | Q(reference__icontains=query))
    if account_id.isdigit():
        qs = qs.filter(lines__account_id=account_id).distinct()
    rows = list(qs[:300])
    reversed_ids = set(JournalEntry.objects.filter(reversal_of__in=[e.pk for e in rows])
                       .values_list("reversal_of_id", flat=True))
    for entry in rows:
        entry.reversed_flag = entry.pk in reversed_ids
        entry.is_reversal = entry.reversal_of_id is not None
    return render(request, "finance/entries.html", {
        "entries": rows, "q": query, "d_from": d_from, "d_to": d_to, "account_id": account_id,
        "accounts": Account.objects.order_by("code"),
    })


@module_required("finance_view")
def entry_detail(request, pk):
    entry = get_object_or_404(JournalEntry.objects.select_related("created_by", "reversal_of"), pk=pk)
    return render(request, "finance/entry_detail.html", {
        "e": entry, "lines": entry.lines.select_related("account"),
        "reversal": JournalEntry.objects.filter(reversal_of=entry).first(),
        "can_manage": request.user.has_module("finance_manage"),
    })


@module_required("finance_manage")
@require_POST
def entry_reverse(request, pk):
    entry = get_object_or_404(JournalEntry, pk=pk)
    try:
        reversal = services.reverse_entry(entry, request.user, request.POST.get("memo", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
        return redirect("finance:entry", pk=pk)
    messages.success(request, f"{entry.number} reversed by {reversal.number}.")
    return redirect("finance:entry", pk=reversal.pk)


@module_required("finance_view")
def accounts(request):
    services.ensure_chart()
    can_manage = request.user.has_module("finance_manage")
    form = AccountForm(request.POST or None) if can_manage else None
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied
        if form.is_valid():
            d = form.cleaned_data
            try:
                services.create_account(code=d["code"], name=d["name"], account_type=d["account_type"], kind=d["kind"])
            except ValidationError as error:
                messages.error(request, _error(error))
            else:
                messages.success(request, "Account added.")
            return redirect("finance:accounts")
    totals = statements.totals_by_account()
    rows = [(a, statements.signed(a, *totals.get(a.pk, (0, 0)))) for a in Account.objects.order_by("code")]
    return render(request, "finance/accounts.html", {"rows": rows, "form": form, "can_manage": can_manage})


@module_required("finance_manage")
@require_POST
def account_toggle(request, pk):
    account = get_object_or_404(Account, pk=pk)
    try:
        services.set_account_active(account, not account.is_active)
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{account.label} is now {'active' if account.is_active else 'inactive'}.")
    return redirect("finance:accounts")


@module_required("finance_view")
def ledger(request):
    services.ensure_chart()
    today = timezone.localdate()
    d_from = _day(request.GET.get("from"), today.replace(day=1))
    d_to = _day(request.GET.get("to"), today)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    accounts_list = Account.objects.order_by("code")
    account_id = request.GET.get("account", "")
    selected = accounts_list.filter(pk=account_id).first() if account_id.isdigit() else None
    return render(request, "finance/ledger.html", {
        "accounts": accounts_list, "selected": selected, "d_from": d_from, "d_to": d_to,
        "data": statements.ledger(selected, d_from, d_to) if selected else None,
    })


@module_required("finance_manage")
@require_POST
def post_missing(request):
    result = autopost.post_missing()
    if result["failed"]:
        messages.error(request, f"Posted {result['posted']}, but {len(result['failed'])} failed: {result['failed'][0][1]}")
    else:
        messages.success(request, f"Posted {result['posted']} entries to the ledger.")
    return redirect("finance:home")


# ---------- Monthly ledger and financial archive ----------

def _month(value):
    """'2026-03' -> (2026, 3); anything else -> the current month."""
    today = timezone.localdate()
    try:
        year, month = (int(part) for part in value.split("-"))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    except (AttributeError, ValueError):
        pass
    return today.year, today.month


def _shift(year, month, step):
    index = year * 12 + (month - 1) + step
    return index // 12, index % 12 + 1


def _is_super(user):
    return user.is_superuser or user.role == "super_admin"


def _monthly_context(request):
    year, month = _month(request.GET.get("month", ""))
    closing = MonthClosing.objects.filter(year=year, month=month).select_related("closed_by").first()
    data = closing.snapshot if closing else services.month_summary(year, month)
    start, end = services.month_bounds(year, month)
    return year, month, closing, data, start, end


@module_required("finance_view")
def monthly(request):
    services.ensure_chart()
    year, month, closing, data, start, end = _monthly_context(request)
    today = timezone.localdate()
    prev_year, prev_month = _shift(year, month, -1)
    next_year, next_month = _shift(year, month, 1)
    entries_qs = JournalEntry.objects.filter(date__gte=start, date__lte=end).prefetch_related("lines")
    return render(request, "finance/monthly.html", {
        "year": year, "month": month, "month_value": f"{year}-{month:02d}", "label": start.strftime("%B %Y"),
        "closing": closing, "d": data, "entries": list(entries_qs[:300]), "entry_total": entries_qs.count(),
        "prev_value": f"{prev_year}-{prev_month:02d}", "next_value": f"{next_year}-{next_month:02d}",
        "can_close": request.user.has_module("finance_manage") and not closing and (year, month) < (today.year, today.month),
        "can_reopen": _is_super(request.user),
        "can_manage": request.user.has_module("finance_manage"),
    })


@module_required("finance_view")
def monthly_pdf(request):
    from reports.views import _pdf_response

    year, month, closing, data, start, end = _monthly_context(request)
    rows = [[a["code"], a["name"], a["type"], a["opening"], a["debit"], a["credit"], a["closing"]] for a in data["accounts"]]
    state = f"Closed {timezone.localtime(closing.closed_at):%d %b %Y}" if closing else "Open month (live figures)"
    report = {
        "title": f"Monthly Ledger - {start:%B %Y}",
        "headers": ["Code", "Account", "Type", "Opening", "Debit", "Credit", "Closing"], "rows": rows,
        "money": [3, 4, 5, 6],
        "summary": [("Opening cash & bank", f"PKR {data['opening_cash']:,}"), ("Money in", f"PKR {data['money_in']:,}"),
                    ("Money out", f"PKR {data['money_out']:,}"), ("Closing cash & bank", f"PKR {data['closing_cash']:,}"),
                    ("Net result", f"PKR {data['net']:,}")],
    }
    return _pdf_response(request, report, state, f"monthly-ledger-{year}-{month:02d}")


@module_required("finance_manage")
@require_POST
def month_close(request):
    year, month = _month(request.POST.get("month", ""))
    try:
        closing = services.close_month(year, month, request.user, request.POST.get("note", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{closing.label} is closed. Its figures are now locked in the archive.")
    return redirect(f"{reverse('finance:monthly')}?month={year}-{month:02d}")


@module_required("finance_manage")
@require_POST
def month_reopen(request, pk):
    if not _is_super(request.user):
        raise PermissionDenied
    closing = get_object_or_404(MonthClosing, pk=pk)
    label, value = closing.label, f"{closing.year}-{closing.month:02d}"
    services.reopen_month(closing)
    messages.success(request, f"{label} is open again.")
    return redirect(f"{reverse('finance:monthly')}?month={value}")


@module_required("finance_view")
def archive(request):
    year = request.GET.get("year", "")
    closings = MonthClosing.objects.select_related("closed_by")
    if year.isdigit():
        closings = closings.filter(year=int(year))
    years = MonthClosing.objects.values_list("year", flat=True).distinct().order_by("-year")
    return render(request, "finance/archive.html", {"closings": closings, "years": years, "selected_year": year})
