from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import records, services
from .forms import EmployeeForm, LeaveForm
from .models import Attendance, Department, Designation, Employee, LeaveRequest


def _error(error):
    return " ".join(error.messages)


def _day(value, default):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return default


@module_required("staff_view")
def employees(request):
    today = timezone.localdate()
    status = request.GET.get("status", "active")
    query = request.GET.get("q", "").strip()
    department = request.GET.get("department", "")
    people = Employee.objects.select_related("department", "designation")
    if status in Employee.Status.values:
        people = people.filter(status=status)
    if department.isdigit():
        people = people.filter(department_id=department)
    if query:
        people = people.filter(Q(full_name__icontains=query) | Q(cnic__icontains=query) | Q(phone__icontains=query))
    marked = {r["status"]: r["n"] for r in Attendance.objects.filter(date=today).values("status").order_by().annotate(n=Count("id"))}
    return render(request, "staff/employee_list.html", {
        "employees": people[:300], "q": query, "selected_status": status, "selected_department": department,
        "departments": Department.objects.all(),
        "active_count": Employee.objects.filter(status=Employee.Status.ACTIVE).count(),
        "present_today": marked.get("present", 0) + marked.get("late", 0) + marked.get("half_day", 0),
        "on_leave_today": marked.get("leave", 0),
        "pending_leaves": LeaveRequest.objects.filter(status=LeaveRequest.Status.PENDING).count(),
        "can_manage": request.user.has_module("staff_manage"),
    })


@module_required("staff_manage")
def employee_new(request):
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        employee = form.save()
        records.onboard(employee, request.user)
        messages.success(request, f"{employee.code} {employee.full_name} added.")
        return redirect("staff:employee", pk=employee.pk)
    return render(request, "staff/employee_form.html", {"form": form, "title": "New employee"})


@module_required("staff_manage")
def employee_edit(request, pk):
    employee = get_object_or_404(Employee.objects.select_related("designation"), pk=pk)
    old_salary, old_designation = employee.basic_salary, employee.designation
    form = EmployeeForm(request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        form.save()
        records.log_form_changes(employee, old_salary, old_designation, request.user)
        messages.success(request, "Employee updated.")
        return redirect("staff:employee", pk=pk)
    return render(request, "staff/employee_form.html", {"form": form, "title": f"Edit {employee.full_name}"})


@module_required("staff_view")
def employee_detail(request, pk):
    employee = get_object_or_404(Employee.objects.select_related("department", "designation", "user"), pk=pk)
    today = timezone.localdate()
    summary = services.attendance_summary(today.replace(day=1), today).get(employee.pk, {})
    return render(request, "staff/employee_detail.html", {
        "e": employee, "summary": summary, "month_label": today.strftime("%B %Y"),
        "balances": services.leave_balance(employee, today.year), "year": today.year,
        "leaves": employee.leaves.all()[:10], "recent": employee.attendance.all()[:14], "today": today,
        "can_manage": request.user.has_module("staff_manage"),
    })


@module_required("staff_manage")
@require_POST
def employee_left(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    leave_date = _day(request.POST.get("leave_date"), None)
    try:
        if not leave_date:
            raise ValidationError("Enter the leaving date.")
        services.mark_left(employee, leave_date, request.POST.get("reason", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{employee.full_name} is marked as left.")
    return redirect("staff:employee", pk=pk)


@module_required("staff_view")
def org(request):
    return render(request, "staff/org.html", {
        "departments": Department.objects.prefetch_related("designations").all(),
        "can_manage": request.user.has_module("staff_manage"),
    })


@module_required("staff_manage")
@require_POST
def org_department_add(request):
    try:
        services.create_department(request.POST.get("name", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, "Department added.")
    return redirect("staff:org")


@module_required("staff_manage")
@require_POST
def org_designation_add(request):
    department = Department.objects.filter(pk=request.POST.get("department") or 0).first()
    try:
        if not department:
            raise ValidationError("Choose a department.")
        services.create_designation(department, request.POST.get("name", ""))
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, "Designation added.")
    return redirect("staff:org")


@module_required("staff_manage")
@require_POST
def org_toggle(request, kind, pk):
    model = {"department": Department, "designation": Designation}.get(kind)
    if not model:
        raise PermissionDenied
    obj = get_object_or_404(model, pk=pk)
    try:
        services.set_org_active(obj, not obj.is_active)
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{obj} is now {'active' if obj.is_active else 'inactive'}.")
    return redirect("staff:org")


@module_required("staff_view")
def attendance(request):
    today = timezone.localdate()
    day = _day(request.POST.get("date") or request.GET.get("date"), today)
    can_mark = request.user.has_module("staff_attendance")
    if request.method == "POST":
        if not can_mark:
            raise PermissionDenied
        rows = {int(key[7:]): (value, request.POST.get(f"note_{key[7:]}", ""))
                for key, value in request.POST.items() if key.startswith("status_") and key[7:].isdigit()}
        try:
            saved = services.save_sheet(day, rows, request.user)
        except ValidationError as error:
            messages.error(request, _error(error))
        else:
            messages.success(request, f"Attendance saved for {saved} employee(s).")
        return redirect(f"{reverse('staff:attendance')}?date={day.isoformat()}")
    existing = {a.employee_id: a for a in Attendance.objects.filter(date=day)}
    return render(request, "staff/attendance.html", {
        "day": day, "today": today, "can_mark": can_mark, "prev_day": day - timedelta(days=1),
        "next_day": day + timedelta(days=1) if day < today else None,
        "sheet": [(e, existing.get(e.pk)) for e in services.sheet_employees(day)],
        "statuses": [(v, label) for v, label in Attendance.Status.choices if v != Attendance.Status.LEAVE],
    })


@module_required("staff_view")
def leave_list(request):
    status = request.GET.get("status", "")
    leaves = LeaveRequest.objects.select_related("employee__department", "decided_by")
    if status in LeaveRequest.Status.values:
        leaves = leaves.filter(status=status)
    return render(request, "staff/leave_list.html", {
        "leaves": leaves[:200], "selected_status": status, "statuses": LeaveRequest.Status.choices,
        "can_decide": request.user.has_module("staff_leave"), "today": timezone.localdate(),
    })


@module_required("staff_leave")
def leave_new(request):
    form = LeaveForm(request.POST or None, initial={"employee": request.GET.get("employee")})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            leave = services.request_leave(d["employee"], kind=d["kind"], start_date=d["start_date"],
                                           end_date=d["end_date"], reason=d["reason"], user=request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{leave.reference} created for {leave.days} working day(s).")
            return redirect("staff:leave_list")
    return render(request, "staff/leave_form.html", {"form": form})


@module_required("staff_leave")
@require_POST
def leave_action(request, pk, action):
    leave = get_object_or_404(LeaveRequest, pk=pk)
    note = request.POST.get("note", "")
    try:
        if action == "approve":
            services.decide_leave(leave, request.user, True, note)
        elif action == "reject":
            services.decide_leave(leave, request.user, False, note)
        elif action == "cancel":
            services.cancel_leave(leave)
        else:
            raise PermissionDenied
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, f"{leave.reference}: {action} done.")
    return redirect("staff:leave_list")

@module_required("staff_manage")
@require_POST
def employee_delete(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    if employee.payslips.exists() or employee.attendance.exists() or employee.leaves.exists():
        messages.error(request, f"{employee.full_name} has payroll, attendance or leave history, so the record is kept. "
                                "Use \"Mark as left\" instead.")
        return redirect("staff:employee", pk=pk)
    name = employee.full_name
    employee.delete()
    messages.success(request, f"Employee {name} deleted.")
    return redirect("staff:employees")


@module_required("staff_manage")
@require_POST
def org_delete(request, kind, pk):
    if kind == "department":
        obj = get_object_or_404(Department, pk=pk)
        in_use = obj.employees.exists() or obj.designations.exists()
        reason = "it still has designations or employees"
    elif kind == "designation":
        obj = get_object_or_404(Designation, pk=pk)
        in_use = obj.employees.exists()
        reason = "employees are assigned to it"
    else:
        raise PermissionDenied
    if in_use:
        messages.error(request, f"{obj.name} cannot be deleted because {reason}. Deactivate it instead.")
    else:
        name = obj.name
        obj.delete()
        messages.success(request, f"{kind.title()} {name} deleted.")
    return redirect("staff:org")


@module_required("staff_manage")
@require_POST
def org_rename(request, kind, pk):
    model = {"department": Department, "designation": Designation}.get(kind)
    if model is None:
        raise PermissionDenied
    obj = get_object_or_404(model, pk=pk)
    name = (request.POST.get("name") or "").strip()
    if not name:
        messages.error(request, "Enter a name.")
    elif model.objects.exclude(pk=pk).filter(name__iexact=name, **({"department": obj.department} if kind == "designation" else {})).exists():
        messages.error(request, f"{name} already exists.")
    else:
        obj.name = name
        obj.save()
        messages.success(request, f"{kind.title()} renamed to {name}.")
    return redirect("staff:org")
