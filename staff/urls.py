from django.urls import path

from . import payroll_views, records_views, views

app_name = "staff"

urlpatterns = [
    path("", views.employees, name="employees"),
    path("employees/new/", views.employee_new, name="employee_new"),
    path("employees/<int:pk>/", views.employee_detail, name="employee"),
    path("employees/<int:pk>/edit/", views.employee_edit, name="employee_edit"),
    path("employees/<int:pk>/left/", views.employee_left, name="employee_left"),
    path("organisation/", views.org, name="org"),
    path("organisation/department/", views.org_department_add, name="org_department_add"),
    path("organisation/designation/", views.org_designation_add, name="org_designation_add"),
    path("organisation/<str:kind>/<int:pk>/toggle/", views.org_toggle, name="org_toggle"),
    path("attendance/", views.attendance, name="attendance"),
    path("leave/", views.leave_list, name="leave_list"),
    path("leave/new/", views.leave_new, name="leave_new"),
    path("leave/<int:pk>/<str:action>/", views.leave_action, name="leave_action"),
    path("payroll/", payroll_views.payroll_home, name="payroll"),
    path("payroll/run/<str:action>/", payroll_views.payroll_action, name="payroll_action"),
    path("payroll/payslips/<int:pk>/", payroll_views.payslip_detail, name="payslip"),
    path("payroll/payslips/<int:pk>/payslip.pdf", payroll_views.payslip_pdf, name="payslip_pdf"),
    path("payroll/payslips/<int:pk>/<str:action>/", payroll_views.payslip_action, name="payslip_action"),
    path("employees/<int:pk>/records/", records_views.records_page, name="records"),
    path("employees/<int:pk>/records/<str:action>/", records_views.records_action, name="records_action"),
]