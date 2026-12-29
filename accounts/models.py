from django.contrib.auth.models import AbstractUser
from django.db import models

from .permissions import ACTIONS, KEY_ACTIONS, MODULES, ROLE_MODULES, default_actions, role_overrides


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
    societies = models.ManyToManyField(
        "society.Society", blank=True, related_name="staff_users",
        help_text="Societies this user may work in. Leave empty to allow every society.")
    can_change_plot = models.BooleanField(
        "May change the plot of a booking", default=False,
        help_text="Given to one or two trusted people. Super Admin can always do it.")

    def accessible_societies(self):
        """Societies this user may switch to (everyone with no assignment, and admins, get all of them)."""
        from society.models import Society

        if self.is_superuser or self.role == self.Role.SUPER_ADMIN:
            return Society.objects.order_by("name")
        assigned = self.societies.order_by("name")
        return assigned if assigned.exists() else Society.objects.order_by("name")

    @property
    def is_all_powerful(self) -> bool:
        return self.is_superuser or self.role == self.Role.SUPER_ADMIN

    @property
    def may_change_plot(self) -> bool:
        return self.is_all_powerful or self.can_change_plot

    def _actions(self, module: str) -> set:
        """Actions this user may take in a module: the saved override for the role, else the built-in default."""
        cache = self.__dict__.setdefault("_perm_cache", {})
        if "overrides" not in cache:
            cache["overrides"] = role_overrides(self.role)
        overrides = cache["overrides"]
        return set(overrides[module]) if module in overrides else default_actions(self.role, module)

    def has_action(self, module: str, action: str) -> bool:
        if self.is_all_powerful:
            return True
        return action in self._actions(module)

    def has_module(self, module: str) -> bool:
        """Accepts an old permission key ("plots_manage") or "module:action" ("plots:delete")."""
        if self.is_all_powerful:
            return True
        if ":" in module:
            slug, action = module.split(":", 1)
            return self.has_action(slug, action)
        info = KEY_ACTIONS.get(module)
        if info is None:
            return module in ROLE_MODULES.get(self.role, set())
        slug, action = info
        cache = self.__dict__.setdefault("_perm_cache", {})
        if "overrides" not in cache:
            cache["overrides"] = role_overrides(self.role)
        if slug not in cache["overrides"]:
            # nobody has edited this module for this role: the fine-grained built-in rules apply unchanged
            return module in ROLE_MODULES.get(self.role, set())
        actions = set(cache["overrides"][slug])
        if action == "write":
            return bool(actions & {"create", "edit", "delete"})
        return action in actions

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.get_role_display()})"



class RolePermission(models.Model):
    """A Super Admin's change to what one role may do in one module (overrides the built-in default)."""

    role = models.CharField(max_length=20, choices=User.Role.choices)
    module = models.CharField(max_length=20)
    can_view = models.BooleanField(default=False)
    can_create = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "module"], name="one_permission_row_per_role_module")]
        ordering = ["role", "module"]

    def __str__(self):
        return f"{self.get_role_display()} / {MODULES.get(self.module, self.module)}"

    @property
    def actions(self) -> set:
        return {a for a in ACTIONS if getattr(self, f"can_{a}")}
