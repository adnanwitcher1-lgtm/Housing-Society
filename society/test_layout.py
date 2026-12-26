from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import User

from .models import Plot, Society


class DrawnMapTests(TestCase):
    def test_import_is_repeatable_and_the_map_is_drawn(self):
        call_command("import_azafi_abadi", stdout=StringIO())
        call_command("import_azafi_abadi", rate=600000, stdout=StringIO())
        society = Society.objects.get(name__icontains="Malik Lal Din")
        plots = Plot._base_manager.filter(block__phase__society=society)
        self.assertEqual(plots.count(), 108)
        self.assertEqual(plots.get(plot_number="40").price, 2100000)
        self.client.force_login(User.objects.create_superuser("boss", password="x-Strong-pass-1"))
        self.client.post(reverse("society:switch"), {"society": society.pk, "next": "/"})
        page = self.client.get(reverse("society:plot_map"))
        self.assertContains(page, "<svg viewBox=\"120 262 396 422\"")
        self.assertContains(page, reverse("society:plot_detail", args=[plots.get(plot_number="1").pk]))
