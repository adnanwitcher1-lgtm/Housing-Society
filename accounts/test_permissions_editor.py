from django.test import TestCase
from django.urls import reverse

from accounts.models import RolePermission, User
from audit.models import AuditEvent
from society.models import Block, Phase, Plot, Society


class PermissionEditorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.boss = User.objects.create_superuser("boss", password="x-Strong-pass-1", role="super_admin")
        cls.clerk = User.objects.create_user("clerk", password="x-Strong-pass-1", role="receptionist")
        cls.admin = User.objects.create_user("adm", password="x-Strong-pass-1", role="society_admin")
        society = Society.objects.create(name="S", address="a")
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="P"), name="A")
        cls.plot = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=100)

    def post(self, role, ticks):
        data = {"role": role}
        data.update({t: "on" for t in ticks})
        return self.client.post(reverse("accounts:permission_save"), data)

    def test_only_super_admin_can_open_or_save(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("accounts:permissions")).status_code, 403)
        self.assertEqual(self.post("receptionist", ["plots__delete"]).status_code, 403)
        self.assertFalse(RolePermission.objects.exists())

    def test_editor_page_renders_for_super_admin(self):
        self.client.force_login(self.boss)
        page = self.client.get(reverse("accounts:permissions") + "?role=accountant")
        self.assertContains(page, "Accountant")
        self.assertContains(page, "plots__view")

    def test_granting_delete_is_enforced_in_backend(self):
        self.client.force_login(self.clerk)
        self.assertEqual(self.client.post(reverse("society:plot_delete", args=[self.plot.pk])).status_code, 403)
        self.client.force_login(self.boss)
        self.post("receptionist", ["plots__view", "plots__delete"])
        self.client.force_login(self.clerk)
        self.assertTrue(User.objects.get(pk=self.clerk.pk).has_action("plots", "delete"))
        self.assertNotEqual(self.client.post(reverse("society:plot_delete", args=[self.plot.pk])).status_code, 403)

    def test_removing_view_blocks_the_module(self):
        self.client.force_login(self.boss)
        self.post("receptionist", [])          # nothing ticked for any module
        self.client.force_login(self.clerk)
        self.assertEqual(self.client.get(reverse("sales:customer_list")).status_code, 403)

    def test_edit_without_view_also_grants_view(self):
        self.client.force_login(self.boss)
        self.post("receptionist", ["plots__edit"])
        row = RolePermission.objects.get(role="receptionist", module="plots")
        self.assertTrue(row.can_view and row.can_edit and not row.can_delete)

    def test_unchanged_module_keeps_no_override_and_reset_works(self):
        self.client.force_login(self.boss)
        self.post("receptionist", ["plots__view", "plots__delete"])
        self.assertTrue(RolePermission.objects.filter(role="receptionist", module="plots").exists())
        self.client.post(reverse("accounts:permission_reset"), {"role": "receptionist"})
        self.assertFalse(RolePermission.objects.filter(role="receptionist").exists())

    def test_super_admin_cannot_be_locked_out(self):
        self.client.force_login(self.boss)
        self.post("receptionist", [])
        self.assertTrue(self.boss.has_action("plots", "delete"))
        self.assertEqual(self.client.get(reverse("accounts:permissions")).status_code, 200)

    def test_permission_changes_are_audited_with_old_and_new_values(self):
        self.client.force_login(self.boss)
        self.post("receptionist", ["plots__view", "plots__delete"])
        self.post("receptionist", ["plots__view", "plots__edit"])
        events = AuditEvent.objects.filter(object_type="accounts.RolePermission")
        self.assertTrue(events.filter(action="create").exists())
        update = events.filter(action="update").first()
        self.assertEqual(update.username, "boss")
        self.assertIn({"field": "can_delete", "old": "True", "new": "False"}, update.changes)
        self.assertIn({"field": "can_edit", "old": "False", "new": "True"}, update.changes)
