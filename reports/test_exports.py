from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from reports.lists import LIST_EXPORTS
from sales.models import Customer
from society.models import Block, Phase, Plot, Society


class Phase2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("boss", password="x-Strong-pass-1", role="super_admin")
        cls.society = Society.objects.create(name="Test Society", address="Somewhere")
        phase = Phase.objects.create(society=cls.society, name="Phase 1")
        cls.block = Block.objects.create(phase=phase, name="A")

    def setUp(self):
        self.client.force_login(self.admin)

    def _plot(self, number="A-1", **extra):
        return Plot.objects.create(block=self.block, plot_number=number, size_marla=5, price=1000000, **extra)

    def test_every_list_exports_a_pdf_even_when_empty(self):
        for kind in LIST_EXPORTS:
            response = self.client.get(reverse("reports:list_pdf", args=[kind]))
            self.assertEqual(response.status_code, 200, kind)
            self.assertTrue(response.content.startswith(b"%PDF"), kind)

    def test_pdf_respects_download_flag_and_permission(self):
        self._plot()
        response = self.client.get(reverse("reports:list_pdf", args=["plots"]) + "?download=1")
        self.assertIn("attachment", response["Content-Disposition"])
        guard = User.objects.create_user("guard", password="x-Strong-pass-1", role="security_guard")
        self.client.force_login(guard)
        self.assertEqual(self.client.get(reverse("reports:list_pdf", args=["plots"])).status_code, 403)

    def test_delete_plot_needs_post_and_removes_a_free_plot(self):
        plot = self._plot()
        url = reverse("society:plot_delete", args=[plot.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Plot.objects.filter(pk=plot.pk).exists())
        self.client.post(url)
        self.assertFalse(Plot.objects.filter(pk=plot.pk).exists())

    def test_delete_customer(self):
        customer = Customer.objects.create(full_name="A B", phone="0300", cnic="33100-1234567-1")
        self.client.post(reverse("sales:customer_delete", args=[customer.pk]))
        self.assertFalse(Customer.objects.filter(pk=customer.pk).exists())

    def test_possession_page_lists_plots_marked_as_possessed(self):
        self._plot("P-9", possession_status=Plot.Possession.POSSESSED, owner_name="Direct Owner")
        page = self.client.get(reverse("operations:possession_list")).content.decode()
        self.assertIn("P-9", page)
        self.assertIn("Direct Owner", page)
