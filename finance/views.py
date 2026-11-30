from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import autopost, services, statements
from .forms import AccountForm, VoucherForm
from .models import Account, JournalEntry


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