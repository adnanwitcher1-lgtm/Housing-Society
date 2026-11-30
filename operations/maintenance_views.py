from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import services
from .forms import StyledMixin
from .models import MaintenanceBill, MaintenanceExpense
from .views import _first_error


def _parse_month(value, default):
    """'2026-12' -> date(2026, 12, 1); 'all' -> None (no month filter); anything else -> default."""
    if value == "all":
        return None
    try:
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    except (ValueError, AttributeError):
        return default


class ExpenseForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = MaintenanceExpense
        fields = ["category", "description", "amount", "spent_on", "vendor", "reference"]
        widgets = {"spent_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError("The amount must be more than zero.")
        return amount

    def clean_spent_on(self):
        day = self.cleaned_data["spent_on"]
        if day > timezone.localdate():
            raise forms.ValidationError("The date cannot be in the future.")
        return day


@module_required("maintenance_view")
def bill_list(request):
    today = timezone.localdate()
    period = _parse_month(request.GET.get("month", ""), today.replace(day=1))
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    base = MaintenanceBill.objects.select_related("plot__block", "customer")
    if period:
        base = base.filter(period=period)
    totals = base.aggregate(
        billed=Sum("amount", filter=~Q(status="waived")), collected=Sum("amount", filter=Q(status="paid")),
        pending=Sum("amount", filter=Q(status="unpaid")),
        overdue=Sum("amount", filter=Q(status="unpaid", due_date__lt=today)))
    bills = base
    if status == "overdue":
        bills = bills.filter(status="unpaid", due_date__lt=today)
    elif status in MaintenanceBill.Status.values:
        bills = bills.filter(status=status)
    if query:
        bills = bills.filter(Q(plot__plot_number__icontains=query) | Q(customer__full_name__icontains=query)
                             | Q(customer__cnic__icontains=query))
    return render(request, "operations/maintenance_list.html", {
        "bills": bills[:300], "q": query, "selected_status": status,
        "statuses": [("unpaid", "Unpaid"), ("overdue", "Overdue"), ("paid", "Paid"), ("waived", "Waived")],
        "month_value": period.strftime("%Y-%m") if period else "", "default_month": today.strftime("%Y-%m"),
        "billed": totals["billed"] or 0, "collected": totals["collected"] or 0,
        "pending": totals["pending"] or 0, "overdue": totals["overdue"] or 0,
        "can_manage": request.user.has_module("maintenance_manage"),
    })


@module_required("maintenance_manage")
@require_POST
def generate(request):
    period = _parse_month(request.POST.get("month", ""), None)
    if not period:
        messages.error(request, "Choose a month to bill.")
        return redirect("operations:maintenance_list")
    try:
        result = services.generate_maintenance_bills(period)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, f"{result['created']} bill(s) created, {result['existing']} already existed, "
                                  f"{result['skipped']} plot(s) skipped (no owner, no rate, or not in possession yet).")
    return redirect(f"{reverse('operations:maintenance_list')}?month={period:%Y-%m}")


@module_required("maintenance_view")
def bill_detail(request, pk):
    bill = get_object_or_404(MaintenanceBill.objects.select_related("plot__block__phase", "customer", "received_by"), pk=pk)
    return render(request, "operations/maintenance_bill.html", {
        "b": bill, "methods": MaintenanceBill.Method.choices,
        "can_collect": request.user.has_module("maintenance_collect"),
        "can_waive": request.user.has_module("maintenance_waive"),
    })


BILL_ACTIONS = {
    "pay": ("maintenance_collect", lambda b, r: services.pay_maintenance_bill(
        b, r.POST.get("method", ""), r.POST.get("reference", ""), r.user), "Payment recorded."),
    "waive": ("maintenance_waive", lambda b, r: services.waive_maintenance_bill(b, r.POST.get("reason", "")), "Bill waived."),
}


@module_required("maintenance_view")
@require_POST
def bill_action(request, pk, action):
    bill = get_object_or_404(MaintenanceBill, pk=pk)
    if action not in BILL_ACTIONS:
        raise PermissionDenied
    module, handler, success = BILL_ACTIONS[action]
    if not request.user.has_module(module):
        raise PermissionDenied
    try:
        handler(bill, request)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, success)
    return redirect("operations:maintenance_bill", pk=pk)


@module_required("maintenance_view")
def expense_list(request):
    today = timezone.localdate()
    period = _parse_month(request.GET.get("month", ""), today.replace(day=1))
    can_manage = request.user.has_module("maintenance_manage")
    form = ExpenseForm(request.POST or None, initial={"spent_on": today}) if can_manage else None
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied
        if form.is_valid():
            expense = form.save(commit=False)
            expense.recorded_by = request.user
            services.save_expense(expense)
            messages.success(request, "Expense recorded.")
            return redirect("operations:maintenance_expenses")

    expenses = MaintenanceExpense.objects.select_related("recorded_by")
    paid = MaintenanceBill.objects.filter(status="paid")
    if period:
        expenses = expenses.filter(spent_on__year=period.year, spent_on__month=period.month)
        paid = paid.filter(paid_on__year=period.year, paid_on__month=period.month)
    by_category = {r["category"]: r["total"] for r in expenses.values("category").order_by().annotate(total=Sum("amount"))}
    breakdown = [(label, by_category[value]) for value, label in MaintenanceExpense.Category.choices if by_category.get(value)]
    spent = sum(by_category.values())
    collected = paid.aggregate(t=Sum("amount"))["t"] or 0
    return render(request, "operations/maintenance_expenses.html", {
        "form": form, "expenses": expenses[:200], "breakdown": breakdown, "spent": spent, "collected": collected,
        "net": collected - spent, "month_value": period.strftime("%Y-%m") if period else "", "can_manage": can_manage,
    })