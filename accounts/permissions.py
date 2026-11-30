"""Role -> module permissions. Extend this dict as new modules are built."""
from functools import wraps

from django.core.exceptions import PermissionDenied

# Module keys used across the project.
ROLE_MODULES = {
    "super_admin": {"*"},
    "society_admin": {
        "dashboard", "plots_view", "plots_manage",
        "customers_view", "customers_manage", "bookings_view", "bookings_manage",
        "payments_view", "payments_record", "payments_verify",
        "finance_view", "finance_post", "finance_manage",
        # Day 4: operations
        "complaints_view", "complaints_manage", "gate_view", "gate_manage",
        "transfers_view", "transfers_manage", "transfers_fee", "transfers_approve",
        "possession_view", "possession_manage", "possession_fee", "possession_approve",
        "maintenance_view", "maintenance_manage", "maintenance_collect", "maintenance_waive",
        "society_view", "society_manage", "costs_view",
        # Layer 2: CRM
        "crm_view", "crm_manage", "crm_assign", "crm_all",
        # Staff
        "staff_view", "staff_manage", "staff_attendance", "staff_leave",
        "staff_records",
        # Payroll
        "payroll_view", "payroll_manage", "payroll_approve", "payroll_pay",
        # Documents
        "documents_view", "documents_issue", "documents_manage",
        "documents_legal",
        # Audit
        "audit_view",
        # System
        "system_manage",
    },
    "accountant": {
        "dashboard", "plots_view", "customers_view", "bookings_view",
        "payments_view", "payments_record", "payments_verify",
        "finance_view", "finance_post", "finance_manage",
        "transfers_view", "transfers_fee",
        "possession_view", "possession_fee",
        "maintenance_view", "maintenance_manage", "maintenance_collect",
        "society_view", "costs_view",
        "staff_view",
        "payroll_view", "payroll_manage", "payroll_pay",
        # Documents
        "documents_view", "documents_issue",
    },
    "sales_manager": {
        "dashboard", "plots_view", "customers_view", "customers_manage", "bookings_view", "bookings_manage",
        "payments_view", "transfers_view", "possession_view", "society_view",
        "crm_view", "crm_manage", "crm_assign", "crm_all",
        # Documents
        "documents_view",
    },
    "sales_executive": {
        "dashboard", "plots_view", "customers_view", "customers_manage", "bookings_view", "bookings_manage",
        "crm_view", "crm_manage",
    },
    "receptionist": {
        "dashboard", "plots_view", "customers_view", "customers_manage", "bookings_view",
        "payments_view", "payments_record",
        "complaints_view", "gate_view", "transfers_view", "transfers_manage",
        "possession_view", "possession_manage",
        "maintenance_view", "maintenance_collect",
        "crm_view", "crm_manage", "crm_all",
        # Documents
        "documents_view", "documents_issue",
    },
    "security_guard": {"dashboard", "gate_view", "gate_manage"},
    "maintenance_staff": {"dashboard", "complaints_view", "complaints_work"},
    "resident": {"portal"},
}


def module_required(module: str):
    """View decorator: user must be logged in and allowed to use `module`."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login  # lazy: avoids app-registry error

                return redirect_to_login(request.get_full_path())
            if not request.user.has_module(module):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator