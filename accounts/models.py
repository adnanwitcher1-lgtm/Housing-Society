from django.contrib.auth.models import AbstractUser
from django.db import models

from .permissions import ROLE_MODULES


class User(AbstractUser):
    """Custom user with the 9 roles from the requirements document."""

    class Role(models.TextChoices):
        SUPER_ADMIN = "super_admin", "Super Admin"
        SOCIETY_ADMIN = "society_admin", "Society Admin"
        ACCOUNTANT = "accountant", "Accountant"
        SALES_MANAGER = "sales_manager", "Sales Manager"
        SALES_EXECUTIVE = "sales_executive", "Sales Executive"
        RECEPTIONIST = "receptionist", "Receptionist"
        SECURITY_GUARD = "security_guard", "Security Guard"
        MAINTENANCE_STAFF = "maintenance_staff", "Maintenance Staff"
        RESIDENT = "resident", "Resident / Customer"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.RECEPTIONIST)
    phone = models.CharField(max_length=20, blank=True)

    def has_module(self, module: str) -> bool:
        if self.is_superuser or self.role == self.Role.SUPER_ADMIN:
            return True
        return module in ROLE_MODULES.get(self.role, set())  # roles defined in permissions.py

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.get_role_display()})"
