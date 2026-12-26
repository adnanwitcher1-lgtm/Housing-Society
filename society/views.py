from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, F, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.utils import timezone

from accounts.permissions import module_required

from django.http import HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import PlotForm
from .layout import drawn_map
from .middleware import SESSION_KEY
from .models import Block, Plot


def dashboard(request):
    """Residents go to their portal; staff see the executive overview."""
    if request.user.is_authenticated and request.user.role == "resident":
        return redirect("portal:home")
    return _dashboard(request)


@module_required("dashboard")
def _dashboard(request):
    from sales.models import Booking, Installment, Payment
    from sales.services import add_months

    by_status = {row["status"]: row["n"] for row in Plot.objects.values("status").annotate(n=Count("id"))}
    from sales.models import Customer
    from operations.models import PossessionRequest

    today_ = timezone.localdate()
    try:
        year, month = (int(x) for x in request.GET.get("month", f"{today_:%Y-%m}").split("-"))
        period_start = today_.replace(year=year, month=month, day=1)
    except (ValueError, TypeError):
        period_start = today_.replace(day=1)
    period_end = add_months(period_start, 1)
    possessed_plots = Plot.objects.filter(possession_status=Plot.Possession.POSSESSED).count()
    context = {
        "period": period_start,
        "period_choices": [add_months(today_.replace(day=1), -n) for n in range(0, 24)],
        "total_possessions": possessed_plots,
        "possessions_in_progress": PossessionRequest.objects.exclude(
            status__in=("handed_over", "rejected")).count(),
        "total_members": Customer.objects.count(),
        "total_plots": sum(by_status.values()),
        "available": by_status.get(Plot.Status.AVAILABLE, 0),
        "booked": by_status.get(Plot.Status.BOOKED, 0),
        "sold": by_status.get(Plot.Status.SOLD, 0),
        "reserved": by_status.get(Plot.Status.RESERVED, 0),
        "total_value": Plot.objects.aggregate(total=Sum("price"))["total"] or 0,
        "sold_value": Plot.objects.filter(status=Plot.Status.SOLD).aggregate(total=Sum("price"))["total"] or 0,
    }

    # Money figures only for roles that may see bookings or payments (not guards / maintenance staff).
    show_finance = request.user.has_module("bookings_view") or request.user.has_module("payments_view")
    context["show_finance"] = show_finance
    if not show_finance:
        return render(request, "society/dashboard.html", context)

    today = timezone.localdate()
    confirmed = Booking.objects.filter(status=Booking.Status.CONFIRMED)
    initial = confirmed.aggregate(t=Sum(F("booking_amount") + F("down_payment")))["t"] or 0
    from_installments = Installment.objects.filter(booking__status=Booking.Status.CONFIRMED).aggregate(t=Sum("paid_amount"))["t"] or 0

    pending = Installment.objects.filter(booking__status=Booking.Status.CONFIRMED, status=Installment.Status.PENDING)
    overdue_items = list(pending.filter(due_date__lt=today))
    due_soon = pending.filter(due_date__gte=today, due_date__lte=today + timedelta(days=30))
    overdue_total = sum(i.amount_due for i in overdue_items)
    due_soon_total = due_soon.aggregate(t=Sum("amount"))["t"] or 0

    # Collections vs plot cost for the last 6 months (cost = plots booked that month; admin / accountant only).
    show_costs = request.user.has_module("costs_view")
    months = []
    first = today.replace(day=1)
    for back in range(5, -1, -1):
        start = add_months(first, -back)
        end = add_months(start, 1)
        month_bookings = confirmed.filter(booking_date__gte=start, booking_date__lt=end)
        booking_money = month_bookings.aggregate(t=Sum(F("booking_amount") + F("down_payment")))["t"] or 0
        payment_money = Payment.objects.filter(
            status=Payment.Status.VERIFIED, paid_on__gte=start, paid_on__lt=end).aggregate(t=Sum("amount"))["t"] or 0
        cost_money = (month_bookings.aggregate(t=Sum("plot__cost_price"))["t"] or 0) if show_costs else 0
        months.append({"label": start.strftime("%b"), "value": booking_money + payment_money, "cost": cost_money})
    top = max([m["value"] for m in months] + [m["cost"] for m in months] + [1])
    for m in months:
        m["height"] = max(2, round(m["value"] * 100 / top))
        m["cost_height"] = max(2, round(m["cost"] * 100 / top))
        m["short"] = f"{m['value'] / 100000:.1f}L" if m["value"] else "0"
        m["cost_short"] = f"{m['cost'] / 100000:.1f}L" if m["cost"] else "0"

    sales_total = confirmed.aggregate(t=Sum(F("total_price") - F("discount")))["t"] or 0
    cost_total = (confirmed.aggregate(t=Sum("plot__cost_price"))["t"] or 0) if show_costs else 0
    profit = sales_total - cost_total
    margin_pct = round(profit * 100 / sales_total) if (show_costs and cost_total and sales_total) else None

    leaderboard = list(
        confirmed.exclude(booked_by=None)
        .values("booked_by__first_name", "booked_by__last_name", "booked_by__username")
        .annotate(n=Count("id"), value=Sum(F("total_price") - F("discount")))
        .order_by("-value")[:5]
    )
    for row in leaderboard:
        row["name"] = f"{row['booked_by__first_name']} {row['booked_by__last_name']}".strip() or row["booked_by__username"]

    month_bookings_all = confirmed.filter(booking_date__gte=period_start, booking_date__lt=period_end)
    month_collection = (
        (month_bookings_all.aggregate(t=Sum(F("booking_amount") + F("down_payment")))["t"] or 0)
        + (Payment.objects.filter(status=Payment.Status.VERIFIED, paid_on__gte=period_start, paid_on__lt=period_end)
           .aggregate(t=Sum("amount"))["t"] or 0))
    verified_all = Payment.objects.filter(status=Payment.Status.VERIFIED)
    pending_dues_total = sum(i.amount_due for i in pending)
    context.update({
        "month_collection": month_collection,
        "pending_dues_total": pending_dues_total,
        "total_payments_count": verified_all.count(),
        "total_payments_sum": verified_all.aggregate(t=Sum("amount"))["t"] or 0,
        "month_payments_count": Payment.objects.filter(status=Payment.Status.VERIFIED, paid_on__gte=period_start,
                                                       paid_on__lt=period_end).count(),
        "collected": initial + from_installments,
        "overdue_count": len(overdue_items),
        "overdue_total": overdue_total,
        "due_soon_count": due_soon.count(),
        "due_soon_total": due_soon_total,
        "waiting_verification": Payment.objects.filter(status=Payment.Status.PENDING).count(),
        "months": months,
        "show_costs": show_costs, "sales_total": sales_total, "cost_total": cost_total,
        "profit": profit, "margin_pct": margin_pct,
        "leaderboard": leaderboard,
        "recent_payments": Payment.objects.filter(status=Payment.Status.VERIFIED).select_related(
            "booking__customer", "booking__plot")[:5],
        "active_bookings": confirmed.count(),
    })
    return render(request, "society/dashboard.html", context)


@module_required("plots_view")
def plot_map(request):
    plots = Plot.objects.select_related("block__phase")
    block_id = request.GET.get("block", "")
    status = request.GET.get("status", "")
    if block_id.isdigit():
        plots = plots.filter(block_id=block_id)
    if status in Plot.Status.values:
        plots = plots.filter(status=status)
    context = {
        "plots": plots,
        "blocks": Block.objects.select_related("phase"),
        "selected_block": block_id,
        "selected_status": status,
        "statuses": Plot.Status.choices,
        "drawn": drawn_map(request.society),
    }
    return render(request, "society/plot_map.html", context)


@module_required("plots_view")
def plot_detail(request, pk):
    plot = get_object_or_404(Plot.objects.select_related("block__phase"), pk=pk)
    return render(request, "society/plot_detail.html", {"plot": plot})


@module_required("plots_manage")
def plot_create(request):
    form = PlotForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        plot = form.save()
        messages.success(request, f"Plot {plot.plot_number} added.")
        return redirect("society:plot_detail", pk=plot.pk)
    return render(request, "society/plot_form.html", {"form": form, "title": "Add new plot"})


@module_required("plots_manage")
def plot_update(request, pk):
    plot = get_object_or_404(Plot, pk=pk)
    form = PlotForm(request.POST or None, instance=plot)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Plot {plot.plot_number} updated.")
        return redirect("society:plot_detail", pk=plot.pk)
    return render(request, "society/plot_form.html", {"form": form, "title": f"Edit plot {plot.plot_number}"})

@module_required("plots_manage")
@require_POST
def plot_delete(request, pk):
    plot = get_object_or_404(Plot, pk=pk)
    if plot.bookings.exists() or plot.maintenance_bills.exists():
        messages.error(request, f"Plot {plot.plot_number} has bookings or bills, so it cannot be deleted. "
                                "Its history is kept; change its status instead.")
        return redirect("society:plot_detail", pk=pk)
    number = plot.plot_number
    plot.delete()
    messages.success(request, f"Plot {number} deleted.")
    return redirect("society:plot_map")


@require_POST
def switch_society(request):
    """Change the society the user is working in. Only societies the user may access are accepted."""
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    wanted = request.POST.get("society", "")
    chosen = next((x for x in request.societies if str(x.pk) == wanted), None)
    if chosen is None:
        messages.error(request, "You do not have access to that society.")
    else:
        request.session[SESSION_KEY] = chosen.pk
        messages.success(request, f"Now working in {chosen.name}.")
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = "/"
    return HttpResponseRedirect(target)
