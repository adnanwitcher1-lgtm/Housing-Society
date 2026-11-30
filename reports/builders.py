from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from audit.models import AuditEvent
from finance import statements as fin
from crm.models import FollowUp, Lead, LeadActivity
from operations.models import MaintenanceBill, MaintenanceExpense
from sales.models import Installment, Payment
from society.models import Plot
from staff import services as hr
from staff.models import Employee, EmployeeRecord, Payslip

def _footer(rows, width, sum_cols, label="TOTAL"):
    out = [""] * width
    out[0] = label
    for c in sum_cols:
        out[c] = sum(r[c] for r in rows)
    return out


def plot_availability(date_from, date_to):
    S = Plot.Status
    data = (
        Plot.objects.values("block__phase__name", "block__name")
        .annotate(
            total=Count("id"),
            available=Count("id", filter=Q(status=S.AVAILABLE)),
            booked=Count("id", filter=Q(status=S.BOOKED)),
            sold=Count("id", filter=Q(status=S.SOLD)),
            reserved=Count("id", filter=Q(status=S.RESERVED)),
        )
        .order_by("block__phase__name", "block__name")
    )
    rows = [[r["block__phase__name"], r["block__name"], r["total"], r["available"],
             r["booked"], r["sold"], r["reserved"]] for r in data]
    return {
        "title": "Plot availability",
        "headers": ["Phase", "Block", "Total", "Available", "Booked", "Sold", "Reserved"],
        "rows": rows,
        "footer": _footer(rows, 7, range(2, 7)),
        "money": [],
    }


def payments_collection(date_from, date_to):
    payments = (
        Payment.objects.filter(status=Payment.Status.VERIFIED, paid_on__range=(date_from, date_to))
        .select_related("booking__customer", "booking__plot")
        .order_by("paid_on", "pk")
    )
    rows = [[p.receipt_no, p.paid_on.strftime("%d-%b-%Y"), p.booking.customer.full_name,
             p.booking.reference, p.booking.plot.plot_number, p.get_method_display(),
             p.amount, p.late_fee] for p in payments]
    return {
        "title": "Payment collection",
        "headers": ["Receipt", "Date", "Customer", "Booking", "Plot", "Method", "Amount (PKR)", "Late fee (PKR)"],
        "rows": rows,
        "footer": _footer(rows, 8, [6, 7]),
        "money": [6, 7],
    }


def pending_dues(date_from, date_to):
    today = timezone.localdate()
    items = (
        Installment.objects.filter(booking__status="confirmed", status=Installment.Status.PENDING, due_date__lt=today)
        .select_related("booking__customer", "booking__plot")
        .order_by("due_date")
    )
    rows = [[i.booking.reference, i.booking.customer.full_name, i.booking.customer.phone,
             i.booking.plot.plot_number, i.number, i.due_date.strftime("%d-%b-%Y"),
             (today - i.due_date).days, i.amount_due] for i in items]
    return {
        "title": "Pending / overdue dues",
        "headers": ["Booking", "Customer", "Phone", "Plot", "Inst. #", "Due date", "Days overdue", "Amount due (PKR)"],
        "rows": rows,
        "footer": _footer(rows, 8, [7]),
        "money": [7],
    }


def lead_performance(date_from, date_to):
    in_range = Q(leads__created_at__date__gte=date_from, leads__created_at__date__lte=date_to)
    team = (
        get_user_model().objects.filter(role="sales_executive", is_active=True)
        .annotate(
            total=Count("leads", filter=in_range),
            hot=Count("leads", filter=in_range & Q(leads__temperature="hot")),
            warm=Count("leads", filter=in_range & Q(leads__temperature="warm")),
            cold=Count("leads", filter=in_range & Q(leads__temperature="cold")),
            won=Count("leads", filter=in_range & Q(leads__status="won")),
            lost=Count("leads", filter=in_range & Q(leads__status="lost")),
        )
        .order_by("first_name", "username")
    )
    rows = [[u.get_full_name() or u.username, u.total, u.hot, u.warm, u.cold, u.won, u.lost,
             round(u.won * 100 / u.total) if u.total else 0] for u in team]
    footer = _footer(rows, 8, range(1, 7))
    footer[7] = round(footer[5] * 100 / footer[1]) if footer[1] else 0
    return {
        "title": "Sales executive performance",
        "headers": ["Executive", "Leads", "Hot", "Warm", "Cold", "Won", "Lost", "Conversion %"],
        "rows": rows,
        "footer": footer,
        "money": [],
    }


def leads_by_source(date_from, date_to):
    labels = dict(Lead.Source.choices)
    data = (
        Lead.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
        .values("source")
        .annotate(total=Count("id"),
                  hot=Count("id", filter=Q(temperature="hot")),
                  won=Count("id", filter=Q(status="won")))
        .order_by("-total")
    )
    rows = [[labels.get(r["source"], r["source"]), r["total"], r["hot"], r["won"]] for r in data]
    return {
        "title": "Leads by source",
        "headers": ["Source", "Leads", "Hot", "Won"],
        "rows": rows,
        "footer": _footer(rows, 4, range(1, 4)),
        "money": [],
    }


UNREACHED = ["no_answer", "busy", "wrong_number"]


def _call_counts():
    return {
        "total": Count("id"),
        "connected": Count("id", filter=Q(outcome="connected")),
        "unreached": Count("id", filter=Q(outcome__in=UNREACHED)),
        "interested": Count("id", filter=Q(response="interested")),
        "callback": Count("id", filter=Q(response="call_back")),
        "not_interested": Count("id", filter=Q(response="not_interested")),
    }


def _calls(date_from, date_to):
    return LeadActivity.objects.filter(kind=LeadActivity.Kind.CALL,
                                       created_at__date__gte=date_from, created_at__date__lte=date_to)


def _call_cells(c):
    """[calls, connected, not reached, result not set, interested, call back, not interested, connect %]"""
    total, connected, unreached = c.get("total", 0), c.get("connected", 0), c.get("unreached", 0)
    return [total, connected, unreached, total - connected - unreached, c.get("interested", 0),
            c.get("callback", 0), c.get("not_interested", 0), round(connected * 100 / total) if total else 0]


def calling_by_executive(date_from, date_to):
    calls = {r["user"]: r for r in _calls(date_from, date_to).values("user").order_by().annotate(**_call_counts())}
    now = timezone.now()
    followups = {
        r["assigned_to"]: r
        for r in FollowUp.objects.filter(due_at__date__gte=date_from, due_at__date__lte=date_to)
        .values("assigned_to").order_by().annotate(
            due=Count("id"),
            completed=Count("id", filter=Q(done=True)),
            missed=Count("id", filter=Q(done=False, due_at__lt=now)),
            pending=Count("id", filter=Q(done=False, due_at__gte=now)),
        )
    }
    team = get_user_model().objects.filter(role="sales_executive", is_active=True).order_by("first_name", "username")
    rows = []
    for u in team:
        f = followups.get(u.pk, {})
        rows.append([u.get_full_name() or u.username] + _call_cells(calls.get(u.pk, {}))
                    + [f.get("due", 0), f.get("completed", 0), f.get("missed", 0), f.get("pending", 0)])
    footer = _footer(rows, 13, [1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12])
    footer[8] = round(footer[2] * 100 / footer[1]) if footer[1] else 0
    return {
        "title": "Daily calling report (by executive)",
        "headers": ["Executive", "Calls", "Connected", "Not reached", "Result not set", "Interested",
                    "Call back", "Not interested", "Connect %", "Follow-ups due", "Done", "Missed", "Pending"],
        "rows": rows,
        "footer": footer,
        "money": [],
    }


def calling_by_day(date_from, date_to):
    data = (_calls(date_from, date_to).annotate(day=TruncDate("created_at")).values("day")
            .order_by("day").annotate(**_call_counts()))
    rows = [[r["day"].strftime("%d-%b-%Y")] + _call_cells(r) for r in data]
    footer = _footer(rows, 9, range(1, 8))
    footer[8] = round(footer[2] * 100 / footer[1]) if footer[1] else 0
    return {
        "title": "Calling activity by day",
        "headers": ["Date", "Calls", "Connected", "Not reached", "Result not set", "Interested",
                    "Call back", "Not interested", "Connect %"],
        "rows": rows,
        "footer": footer,
        "money": [],
    }


def maintenance_dues(date_from, date_to):
    today = timezone.localdate()
    bills = (MaintenanceBill.objects.filter(status=MaintenanceBill.Status.UNPAID, due_date__lt=today)
             .select_related("plot", "customer").order_by("due_date", "plot__plot_number"))
    rows = [[b.reference, b.plot.plot_number, b.customer.full_name, b.customer.phone, b.period.strftime("%b %Y"),
             b.due_date.strftime("%d-%b-%Y"), (today - b.due_date).days, b.amount] for b in bills]
    return {
        "title": "Pending maintenance dues",
        "headers": ["Bill", "Plot", "Owner", "Phone", "Month", "Due date", "Days overdue", "Amount due (PKR)"],
        "rows": rows,
        "footer": _footer(rows, 8, [7]),
        "money": [7],
    }


def maintenance_fund(date_from, date_to):
    collected = (MaintenanceBill.objects.filter(status=MaintenanceBill.Status.PAID, paid_on__range=(date_from, date_to))
                 .aggregate(t=Sum("amount"))["t"] or 0)
    spent = {r["category"]: r["t"] for r in MaintenanceExpense.objects
             .filter(spent_on__range=(date_from, date_to)).values("category").order_by().annotate(t=Sum("amount"))}
    labels = dict(MaintenanceExpense.Category.choices)
    rows = [["Maintenance collected from residents", "Income", collected]]
    rows += [[labels[c], "Expense", spent[c]] for c in labels if spent.get(c)]
    return {
        "title": "Maintenance income vs expenses",
        "headers": ["Item", "Type", "Amount (PKR)"],
        "rows": rows,
        "footer": ["NET (income - expenses)", "", collected - sum(spent.values())],
        "money": [2],
    }


def fin_trial_balance(date_from, date_to):
    rows = [[a.code, a.name, a.get_type_display(), debit, credit] for a, debit, credit in fin.trial_balance(date_to)]
    return {
        "title": "Trial balance",
        "headers": ["Code", "Account", "Type", "Debit (PKR)", "Credit (PKR)"],
        "rows": rows,
        "footer": _footer(rows, 5, [3, 4]),
        "money": [3, 4],
    }


def fin_profit_loss(date_from, date_to):
    pl = fin.profit_and_loss(date_from, date_to)
    rows = ([["Income", a.label, amount] for a, amount in pl["income"]]
            + [["Expense", a.label, amount] for a, amount in pl["expense"]])
    return {
        "title": "Profit & loss",
        "headers": ["Section", "Account", "Amount (PKR)"],
        "rows": rows,
        "footer": ["NET PROFIT / (LOSS)", "", pl["net"]],
        "money": [2],
    }


def fin_balance_sheet(date_from, date_to):
    bs = fin.balance_sheet(date_to)
    rows = ([["Assets", a.label, amount] for a, amount in bs["assets"]]
            + [["Liabilities", a.label, amount] for a, amount in bs["liabilities"]]
            + [["Equity", a.label, amount] for a, amount in bs["equity"]]
            + [["Equity", "Earnings to date", bs["earnings"]],
               ["Total", "Liabilities + equity", bs["liabilities_and_equity"]]])
    return {
        "title": "Balance sheet",
        "headers": ["Section", "Account", "Amount (PKR)"],
        "rows": rows,
        "footer": ["TOTAL ASSETS", "", bs["total_assets"]],
        "money": [2],
    }


def fin_daily_cash(date_from, date_to):
    data = fin.daily_cash(date_from, date_to)
    rows = [[r["date"].strftime("%d-%b-%Y"), r["opening"], r["money_in"], r["money_out"], r["closing"]]
            for r in data["rows"]]
    return {
        "title": "Daily cash & bank report",
        "headers": ["Date", "Opening (PKR)", "Money in (PKR)", "Money out (PKR)", "Closing (PKR)"],
        "rows": rows,
        "footer": ["TOTAL", data["opening"], data["total_in"], data["total_out"], data["closing"]],
        "money": [1, 2, 3, 4],
    }
def hr_attendance(date_from, date_to):
    summary = hr.attendance_summary(date_from, date_to)
    people = (Employee.objects.filter(join_date__lte=date_to).filter(Q(status="active") | Q(leave_date__gte=date_from))
              .select_related("department").order_by("department__name", "full_name"))
    rows = []
    for e in people:
        c = summary.get(e.pk, {})
        present, late, half, absent, leave = (c.get(k, 0) for k in ("present", "late", "half_day", "absent", "leave"))
        counted = present + late + half + absent
        rows.append([e.code, e.full_name, e.department.name, present, late, half, absent, leave,
                     round((present + late + half / 2) * 100 / counted) if counted else 0])
    footer = _footer(rows, 9, range(3, 8))
    counted = sum(footer[3:7])
    footer[8] = round((footer[3] + footer[4] + footer[5] / 2) * 100 / counted) if counted else 0
    return {
        "title": "Attendance summary",
        "headers": ["Code", "Employee", "Department", "Present", "Late", "Half day", "Absent", "Leave", "Attendance %"],
        "rows": rows,
        "footer": footer,
        "money": [],
    }


def hr_employees(date_from, date_to):
    people = (Employee.objects.filter(status="active").select_related("department", "designation")
              .order_by("department__name", "full_name"))
    rows = [[e.code, e.full_name, e.cnic, e.phone, e.department.name, e.designation.name,
             e.join_date.strftime("%d-%b-%Y"), e.basic_salary] for e in people]
    return {
        "title": "Employee directory (active)",
        "headers": ["Code", "Name", "CNIC", "Phone", "Department", "Designation", "Joined", "Basic salary (PKR)"],
        "rows": rows,
        "footer": _footer(rows, 8, [7]),
        "money": [7],
    }

def hr_payroll(date_from, date_to):
    slips = (Payslip.objects.filter(period__gte=date_from.replace(day=1), period__lte=date_to)
             .select_related("employee__department").order_by("period", "employee__full_name"))
    rows = [[s.period.strftime("%b %Y"), s.employee.full_name, s.employee.department.name, s.basic_salary,
             s.scheduled_days, s.absent_days, s.half_days, s.unpaid_leave_days, s.earned, s.deduction,
             s.allowances, s.other_deductions, s.net_pay, s.get_status_display()] for s in slips]
    return {
        "title": "Payroll sheet",
        "headers": ["Month", "Employee", "Department", "Basic (PKR)", "Days", "Absent", "Half days", "Unpaid leave",
                    "Earned (PKR)", "Deductions (PKR)", "Allowances (PKR)", "Other ded. (PKR)", "Net pay (PKR)", "Status"],
        "rows": rows,
        "footer": _footer(rows, 14, range(3, 13)),
        "money": [3, 8, 9, 10, 11, 12],
    }


def hr_performance(date_from, date_to):
    summary = hr.attendance_summary(date_from, date_to)
    stats = {r["employee"]: r for r in EmployeeRecord.objects.filter(date__gte=date_from, date__lte=date_to)
             .values("employee").order_by().annotate(
                 reviews=Count("id", filter=Q(kind="review")), avg=Avg("rating"),
                 awards=Count("id", filter=Q(kind="award")), warnings=Count("id", filter=Q(kind="warning")))}
    people = (Employee.objects.filter(join_date__lte=date_to).filter(Q(status="active") | Q(leave_date__gte=date_from))
              .select_related("department").order_by("department__name", "full_name"))
    rows = []
    for e in people:
        c, s = summary.get(e.pk, {}), stats.get(e.pk, {})
        present, late, half, absent = (c.get(k, 0) for k in ("present", "late", "half_day", "absent"))
        counted = present + late + half + absent
        percent = round((present + late + half / 2) * 100 / counted) if counted else 0
        avg = s.get("avg")
        rows.append([e.code, e.full_name, e.department.name, percent, late, absent, s.get("reviews", 0),
                     round(avg, 1) if avg is not None else "", s.get("awards", 0), s.get("warnings", 0)])
    return {
        "title": "Employee performance",
        "headers": ["Code", "Employee", "Department", "Attendance %", "Late days", "Absent days", "Reviews",
                    "Avg rating", "Awards", "Warnings"],
        "rows": rows,
        "footer": _footer(rows, 10, [4, 5, 6, 8, 9]),
        "money": [],
    }


def audit_log(date_from, date_to):
    events = (AuditEvent.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
              .order_by("-created_at")[:50000])
    rows = [[timezone.localtime(e.created_at).strftime("%d-%b-%Y %H:%M:%S"), e.username or "system", e.role,
             e.get_action_display(), e.object_type, e.object_repr, e.details, e.ip] for e in events]
    return {
        "title": "Audit log",
        "headers": ["When", "User", "Role", "Action", "Record type", "Record", "Details", "IP"],
        "rows": rows,
        "footer": [f"{len(rows)} events"] + [""] * 7,
        "money": [],
    }


REPORTS = {
    "plots": {"title": "Plot availability", "desc": "Phase and block-wise plot status.",
              "perm": "plots_view", "build": plot_availability, "dates": False},
    "collection": {"title": "Payment collection", "desc": "Verified payments received in a date range.",
                   "perm": "payments_view", "build": payments_collection, "dates": True},
    "dues": {"title": "Pending / overdue dues", "desc": "Every overdue installment as of today.",
             "perm": "payments_view", "build": pending_dues, "dates": False},
    "performance": {"title": "Sales executive performance", "desc": "Leads, hot leads and conversions per executive.",
                    "perm": "crm_all", "build": lead_performance, "dates": True},
    "sources": {"title": "Leads by source", "desc": "Facebook, Instagram, WhatsApp, walk-in and more.",
                "perm": "crm_all", "build": leads_by_source, "dates": True},
    "calling": {"title": "Daily calling report (by executive)",
                "desc": "Calls, connected, responses and follow-ups per executive.",
                "perm": "crm_all", "build": calling_by_executive, "dates": True},
    "calling_days": {"title": "Calling activity by day",
                     "desc": "Day-by-day calls and customer responses.",
                     "perm": "crm_all", "build": calling_by_day, "dates": True},
    "maint_dues": {"title": "Pending maintenance dues", "desc": "Overdue maintenance bills as of today.",
                   "perm": "maintenance_view", "build": maintenance_dues, "dates": False},
    "maint_fund": {"title": "Maintenance income vs expenses", "desc": "Collections against electricity, water, lights, parks and other costs.",
                   "perm": "maintenance_view", "build": maintenance_fund, "dates": True},
    "fin_pl": {"title": "Profit & loss", "desc": "Income less expenses for the period.",
               "perm": "finance_view", "build": fin_profit_loss, "dates": True},
    "fin_bs": {"title": "Balance sheet", "desc": "Assets, liabilities and equity as of the end date.",
               "perm": "finance_view", "build": fin_balance_sheet, "dates": True},
    "fin_tb": {"title": "Trial balance", "desc": "Every account's balance as of the end date. Debits equal credits.",
               "perm": "finance_view", "build": fin_trial_balance, "dates": True},
    "fin_cash": {"title": "Daily cash & bank report", "desc": "Money in and out of cash and bank, day by day.",
                 "perm": "finance_view", "build": fin_daily_cash, "dates": True},
    "hr_attendance": {"title": "Attendance summary", "desc": "Present, late, absent and leave days per employee, with attendance %.",
                      "perm": "staff_view", "build": hr_attendance, "dates": True},
    "hr_employees": {"title": "Employee directory", "desc": "Active employees with department, designation and salary.",
                     "perm": "staff_view", "build": hr_employees, "dates": False},
    "hr_payroll": {"title": "Payroll sheet", "desc": "Salary sheet per month: earned, deductions, allowances and net pay.",
                   "perm": "payroll_view", "build": hr_payroll, "dates": True},
    "hr_performance": {"title": "Employee performance", "desc": "Attendance %, reviews and average rating, awards and warnings.",
                       "perm": "staff_records", "build": hr_performance, "dates": True},
    "audit_log": {"title": "Audit log", "desc": "Logins, changes to records, file access and exports in a period.",
                  "perm": "audit_view", "build": audit_log, "dates": True},
}