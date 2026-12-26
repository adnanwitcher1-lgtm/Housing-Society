import io
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from accounts.models import User
from society.models import Block, Phase, Plot, Society

from .forms import CustomerForm
from .models import Booking, Customer


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 25), "navy").save(buffer, "PNG")
    return SimpleUploadedFile("p.png", buffer.getvalue(), content_type="image/png")


DATA = {"full_name": "Ali", "phone": "0300", "cnic": "33100-1234567-1"}


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SalesContractTests(TestCase):
    def test_both_photos_are_required_once(self):
        form = CustomerForm(DATA)
        self.assertFalse(form.is_valid())
        self.assertIn("photo", form.errors)
        self.assertIn("nominee_photo", form.errors)
        form = CustomerForm(DATA, {"photo": photo(), "nominee_photo": photo()})
        self.assertTrue(form.is_valid(), form.errors)
        customer = form.save()
        self.assertTrue(CustomerForm(DATA, instance=customer).is_valid())

    def test_print_has_title_order_photos_and_no_static_logo(self):
        society = Society.objects.create(name="Malik Lal Din", logo=photo())
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="P1"), name="A")
        plot = Plot.objects.create(block=block, plot_number="44", size_marla="2.5", price=1000000, dimensions="15 x 45")
        customer = Customer.objects.create(society=society, photo=photo(), nominee_photo=photo(), **DATA)
        booking = Booking.objects.create(customer=customer, plot=plot, total_price=1000000,
                                         first_due_date="2027-01-01")
        self.client.force_login(User.objects.create_superuser("boss", password="x-Strong-pass-1"))
        page = self.client.get(reverse("sales:booking_print", args=[booking.pk])).content.decode()
        self.assertIn("SALES CONTRACT", page)
        self.assertLess(page.index("Plot details"), page.index("Payment details"))
        self.assertLess(page.index("Payment details"), page.index("Buyer's information"))
        self.assertEqual(page.count("data:image/png;base64,"), 3)
        self.assertNotIn("logo.jpg", page)
        self.assertIn("675", page)
