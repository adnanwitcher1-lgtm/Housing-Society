from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from sales.models import Booking, Customer
from society.models import Block, Phase, Plot, Society
from society.scope import current_society_id


def make_society(name, plot_number):
    society = Society.objects.create(name=name, address=f"{name} road")
    phase = Phase.objects.create(society=society, name="Phase 1")
    block = Block.objects.create(phase=phase, name="A")
    plot = Plot.objects.create(block=block, plot_number=plot_number, size_marla=5, price=1000000)
    return society, plot


class MultiSocietyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("boss", password="x-Strong-pass-1", role="super_admin")
        cls.s1, cls.p1 = make_society("Alpha Society", "A-1")
        cls.s2, cls.p2 = make_society("Beta Society", "B-1")
        cls.c1 = Customer.objects.create(full_name="Alpha Buyer", phone="0300", cnic="33100-1234567-1", society=cls.s1)
        cls.c2 = Customer.objects.create(full_name="Beta Buyer", phone="0301", cnic="33100-1234567-1", society=cls.s2)

    def setUp(self):
        self.client.force_login(self.admin)

    def switch(self, society):
        self.client.post(reverse("society:switch"), {"society": society.pk, "next": "/"})

    def test_same_cnic_allowed_in_two_societies(self):
        self.assertEqual(Customer._base_manager.filter(cnic="33100-1234567-1").count(), 2)

    def test_lists_show_only_the_active_society(self):
        self.switch(self.s1)
        page = self.client.get(reverse("society:plot_map")).content.decode()
        self.assertIn("A-1", page)
        self.assertNotIn("B-1", page)
        page = self.client.get(reverse("sales:customer_list")).content.decode()
        self.assertIn("Alpha Buyer", page)
        self.assertNotIn("Beta Buyer", page)
        self.switch(self.s2)
        page = self.client.get(reverse("society:plot_map")).content.decode()
        self.assertIn("B-1", page)
        self.assertNotIn("A-1", page)

    def test_a_record_of_another_society_is_not_found(self):
        self.switch(self.s1)
        self.assertEqual(self.client.get(reverse("society:plot_detail", args=[self.p2.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("sales:customer_detail", args=[self.c2.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("society:plot_delete", args=[self.p2.pk])).status_code, 404)

    def test_new_records_get_the_active_society(self):
        self.switch(self.s2)
        import io
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image

        def photo():
            buffer = io.BytesIO()
            Image.new("RGB", (8, 8)).save(buffer, "PNG")
            return SimpleUploadedFile("p.png", buffer.getvalue(), content_type="image/png")

        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            self.client.post(reverse("sales:customer_create"), {
                "full_name": "New Beta", "phone": "0302", "cnic": "33100-7654321-1",
                "photo": photo(), "nominee_photo": photo()})
        created = Customer._base_manager.get(cnic="33100-7654321-1")
        self.assertEqual(created.society_id, self.s2.pk)

    def test_pdf_exports_follow_the_active_society(self):
        self.switch(self.s1)
        pdf = self.client.get(reverse("reports:list_pdf", args=["plots"])).content
        self.assertTrue(pdf.startswith(b"%PDF"))
        from reports.lists import plots
        from django.test import RequestFactory
        from society.scope import set_current, reset_current
        token = set_current(self.s1.pk)
        try:
            rows = plots(RequestFactory().get("/"))["rows"]
        finally:
            reset_current(token)
        self.assertEqual([r[0] for r in rows], ["A-1"])

    def test_user_limited_to_one_society_cannot_switch_to_another(self):
        manager = User.objects.create_user("mgr", password="x-Strong-pass-1", role="society_admin")
        manager.societies.add(self.s1)
        self.client.force_login(manager)
        self.client.post(reverse("society:switch"), {"society": self.s2.pk, "next": "/"})
        page = self.client.get(reverse("society:plot_map")).content.decode()
        self.assertIn("A-1", page)
        self.assertNotIn("B-1", page)

    def test_switch_rejects_open_redirect(self):
        response = self.client.post(reverse("society:switch"), {"society": self.s1.pk, "next": "https://evil.example/"})
        self.assertEqual(response["Location"], "/")

    def test_dashboard_counts_follow_the_society(self):
        self.switch(self.s1)
        page = self.client.get(reverse("society:dashboard")).content.decode()
        self.assertIn("Alpha Society", page)
        self.assertIn("TOTAL MEMBERS", page)

    def test_society_create_edit_delete(self):
        self.client.post(reverse("setup:society_create"), {"name": "Gamma", "address": "", "registration_no": "",
                                                           "phone": "", "email": "", "rules": ""})
        gamma = Society.objects.get(name="Gamma")
        self.switch(self.s1)
        self.client.post(reverse("setup:society_delete", args=[self.s2.pk]))
        self.assertTrue(Society.objects.filter(pk=self.s2.pk).exists())          # holds data: protected
        self.client.post(reverse("setup:society_delete", args=[gamma.pk]))
        self.assertFalse(Society.objects.filter(pk=gamma.pk).exists())           # empty: deleted

    def test_no_society_active_outside_requests(self):
        self.assertIsNone(current_society_id())
        self.assertEqual(Plot.objects.count(), 2)


class FormChoiceScopingTests(TestCase):
    """Dropdowns of forms (built at import time) must only offer the active society's records."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("boss2", password="x-Strong-pass-1", role="super_admin")
        cls.s1, cls.p1 = make_society("Alpha Society", "A-1")
        cls.s2, cls.p2 = make_society("Beta Society", "B-1")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_plot_form_only_offers_blocks_of_the_active_society(self):
        self.client.post(reverse("society:switch"), {"society": self.s1.pk, "next": "/"})
        page = self.client.get(reverse("society:plot_create")).content.decode()
        select = page.split('id="id_block"')[1].split("</select>")[0]
        self.assertIn(f'value="{self.p1.block_id}"', select)
        self.assertNotIn(f'value="{self.p2.block_id}"', select)

    def test_plot_cannot_be_added_to_a_block_of_another_society(self):
        self.client.post(reverse("society:switch"), {"society": self.s1.pk, "next": "/"})
        response = self.client.post(reverse("society:plot_create"), {
            "block": self.p2.block_id, "plot_number": "Z-9", "size_marla": "5", "category": "residential",
            "price": "100", "status": "available", "development_status": "developed",
            "possession_status": "not_possessed"})
        self.assertEqual(response.status_code, 200)               # form error, no redirect to a 404
        self.assertFalse(Plot._base_manager.filter(plot_number="Z-9").exists())

    def test_new_plot_opens_after_saving(self):
        self.client.post(reverse("society:switch"), {"society": self.s2.pk, "next": "/"})
        response = self.client.post(reverse("society:plot_create"), {
            "block": self.p2.block_id, "plot_number": "B-2", "size_marla": "5", "category": "residential",
            "price": "100", "status": "available", "development_status": "developed",
            "possession_status": "not_possessed"}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "B-2")
