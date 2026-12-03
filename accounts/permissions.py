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


# ---- Module / action matrix (the permission editor) ----
ACTIONS = ("view", "create", "edit", "delete")
ACTION_LABELS = {"view": "View", "create": "Create", "edit": "Edit", "delete": "Delete"}

# slug -> label. Each module's keys are listed in KEY_ACTIONS below.
MODULES = {
    "plots": "Plots", "customers": "Customers / Members", "bookings": "Bookings", "payments": "Payments",
    "finance": "Accounts & Finance", "complaints": "Complaints", "gate": "Security & Visitors",
    "transfers": "Property Transfers", "possession": "Possession", "maintenance": "Maintenance Billing",
    "society": "Society Setup", "crm": "CRM / Leads", "staff": "Staff", "payroll": "Payroll",
    "documents": "Documents",
}

# Existing permission key -> (module, action). "write" means create + edit + delete together:
# the real action is then taken from the request (see request_action).
KEY_ACTIONS = {
    "plots_view": ("plots", "view"), "plots_manage": ("plots", "write"),
    "customers_view": ("customers", "view"), "customers_manage": ("customers", "write"),
    "bookings_view": ("bookings", "view"), "bookings_manage": ("bookings", "write"),
    "payments_view": ("payments", "view"), "payments_record": ("payments", "create"), "payments_verify": ("payments", "edit"),
    "finance_view": ("finance", "view"), "finance_post": ("finance", "create"), "finance_manage": ("finance", "write"),
    "complaints_view": ("complaints", "view"), "complaints_manage": ("complaints", "write"),
    "gate_view": ("gate", "view"), "gate_manage": ("gate", "write"),
    "transfers_view": ("transfers", "view"), "transfers_manage": ("transfers", "write"),
    "transfers_fee": ("transfers", "edit"), "transfers_approve": ("transfers", "edit"),
    "possession_view": ("possession", "view"), "possession_manage": ("possession", "write"),
    "possession_fee": ("possession", "edit"), "possession_approve": ("possession", "edit"),
    "maintenance_view": ("maintenance", "view"), "maintenance_manage": ("maintenance", "write"),
    "maintenance_collect": ("maintenance", "create"), "maintenance_waive": ("maintenance", "edit"),
    "society_view": ("society", "view"), "society_manage": ("society", "write"),
    "crm_view": ("crm", "view"), "crm_manage": ("crm", "write"), "crm_assign": ("crm", "edit"),
    "staff_view": ("staff", "view"), "staff_manage": ("staff", "write"), "staff_attendance": ("staff", "create"),
    "staff_leave": ("staff", "edit"), "staff_records": ("staff", "edit"),
    "payroll_view": ("payroll", "view"), "payroll_manage": ("payroll", "write"),
    "payroll_approve": ("payroll", "edit"), "payroll_pay": ("payroll", "edit"),
    "documents_view": ("documents", "view"), "documents_issue": ("documents", "create"),
    "documents_manage": ("documents", "write"),
}
EDITABLE_ROLES = ["society_admin", "accountant", "sales_manager", "sales_executive", "receptionist",
                  "security_guard", "maintenance_staff"]


def default_actions(role: str, module: str) -> set:
    """What a role may do in a module before anyone edits it (derived from ROLE_MODULES)."""
    keys = ROLE_MODULES.get(role, set())
    if "*" in keys:
        return set(ACTIONS)
    allowed = set()
    for key, (mod, action) in KEY_ACTIONS.items():
        if mod == module and key in keys:
            allowed |= {"create", "edit", "delete"} if action == "write" else {action}
    return allowed


def role_overrides(role: str) -> dict:
    """{module: set(actions)} saved by a Super Admin in the permission editor."""
    from .models import RolePermission  # lazy: models import this module

    return {row.module: row.actions for row in RolePermission.objects.filter(role=role)}


def request_action(request) -> str:
    """create / edit / delete for a request to a "write" view, judged from its URL name."""
    match = getattr(request, "resolver_match", None)
    name = (match.url_name if match else "") or ""
    if "delete" in name or "remove" in name:
        return "delete"
    if any(word in name for word in ("new", "create", "add")):
        return "create"
    return "edit"


def module_required(module: str):
    """View decorator: user must be logged in and allowed to use `module` (and the action the request performs)."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login  # lazy: avoids app-registry error

                return redirect_to_login(request.get_full_path())
            if not request.user.has_module(module):
                raise PermissionDenied
            info = KEY_ACTIONS.get(module)
            if info and info[1] == "write" and not request.user.has_action(info[0], request_action(request)):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        wrapper.module_key = module
        return wrapper

    return decorator
