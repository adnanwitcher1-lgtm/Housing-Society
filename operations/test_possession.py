from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import F
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from notifications.models import Notification
from operations import services as ops
from operations.models import PossessionRequest
from sales import services as sales
from sales.models import Booking, Customer, Installment
from society.models import Block, Phase, Plot, Society

User = get_user_model()


@override_settings(POSSESSION_CHARGE_PER_MARLA=1000)
class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        society = Society.objects.create(name="Green Valley")
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="Phase 1"), name="A")
        self.plot = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=1000000)
        self.customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567",
                                                email="ali@example.com", cnic="33100-1234567-1")
        self.admin = User.objects.create_user("admin1", password="pass12345", role="society_admin")
        self.booking = sales.confirm_booking(Booking(
            customer=self.customer, plot=self.plot, total_price=1000000, booking_amount=100000,
            down_payment=100000, num_installments=4, first_due_date=self.today + timedelta(days=30)))

    def pay_in_full(self):
        Installment.objects.filter(booking=self.booking).update(status=Installment.Status.PAID, paid_amount=F("amount"))

    def to_approved(self):
        self.pay_in_full()
        req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        ops.possession_inspect(req, self.admin, True, "All good")
        ops.possession_record_charges(req, "cash", "R-1")
        ops.possession_approve(req, self.admin)
        return req


class PossessionServiceTests(Base):
    def test_unpaid_booking_blocks_dues_clearance(self):
        req = ops.create_possession(self.booking, user=self.admin)
        self.assertEqual(req.charges_amount, 5000)          # 5 marla x 1,000
        with self.assertRaisesMessage(ValidationError, "fully paid"):
            ops.possession_clear_dues(req)

    def test_full_flow(self):
        req = self.to_approved()
        ops.possession_hand_over(req, self.admin, received_by_name="Ali Khan",
                                 received_by_cnic="33100-1234567-1", possession_date=self.today)
        req.refresh_from_db()
        self.plot.refresh_from_db()
        self.assertEqual(req.status, "handed_over")
        self.assertEqual(self.plot.possession_status, "possessed")
        self.assertEqual(req.possession_date, self.today)
        self.assertEqual(req.received_by_name, "Ali Khan")
        self.assertEqual(Notification.objects.filter(body__contains="is approved").count(), 2)
        self.assertEqual(Notification.objects.filter(body__contains="was handed over").count(), 2)

    def test_failed_inspection_keeps_stage(self):
        self.pay_in_full()
        req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        with self.assertRaises(ValidationError):
            ops.possession_inspect(req, self.admin, False, "")
        self.assertFalse(ops.possession_inspect(req, self.admin, False, "Boundary wall incomplete"))
        req.refresh_from_db()
        self.assertEqual(req.status, "dues_cleared")
        self.assertTrue(req.inspection_remarks.startswith("FAILED"))
        self.assertTrue(ops.possession_inspect(req, self.admin, True, "Fixed"))
        req.refresh_from_db()
        self.assertEqual(req.status, "inspected")

    def test_zero_charges_skip_payment_stage(self):
        self.pay_in_full()
        with self.settings(POSSESSION_CHARGE_PER_MARLA=0):
            req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        ops.possession_inspect(req, self.admin, True, "OK")
        req.refresh_from_db()
        self.assertEqual(req.status, "charges_paid")

    def test_one_open_request_per_booking(self):
        req = ops.create_possession(self.booking, user=self.admin)
        with self.assertRaisesMessage(ValidationError, "in progress"):
            ops.create_possession(self.booking, user=self.admin)
        ops.possession_reject(req, "Changed mind")
        self.assertEqual(ops.create_possession(self.booking, user=self.admin).status, "requested")

    def test_blocked_when_already_possessed(self):
        Plot.objects.filter(pk=self.plot.pk).update(possession_status="possessed")
        with self.assertRaisesMessage(ValidationError, "already been given"):
            ops.create_possession(self.booking, user=self.admin)

    def test_blocked_while_transfer_open(self):
        ops.create_transfer(self.booking, new_owner_name="Sara Ahmed", new_owner_cnic="33100-7654321-9",
                            new_owner_phone="03007654321", user=self.admin)
        with self.assertRaisesMessage(ValidationError, "transfer"):
            ops.create_possession(self.booking, user=self.admin)

    def test_steps_must_follow_order(self):
        self.pay_in_full()
        req = ops.create_possession(self.booking, user=self.admin)
        with self.assertRaisesMessage(ValidationError, "not available"):
            ops.possession_inspect(req, self.admin, True, "x")
        ops.possession_clear_dues(req)
        with self.assertRaisesMessage(ValidationError, "not available"):
            ops.possession_clear_dues(req)
        with self.assertRaisesMessage(ValidationError, "not available"):
            ops.possession_hand_over(req, self.admin, received_by_name="Ali")

    def test_hand_over_validation(self):
        req = self.to_approved()
        with self.assertRaises(ValidationError):
            ops.possession_hand_over(req, self.admin, received_by_name="  ")
        with self.assertRaisesMessage(ValidationError, "future"):
            ops.possession_hand_over(req, self.admin, received_by_name="Ali", possession_date=self.today + timedelta(days=1))
        with self.assertRaises(ValidationError):
            ops.possession_hand_over(req, self.admin, received_by_name="Ali", received_by_cnic="123")
        self.plot.refresh_from_db()
        self.assertEqual(self.plot.possession_status, "not_possessed")      # nothing changed by the failures

    def test_dues_rechecked_on_approval(self):
        self.pay_in_full()
        req = ops.create_possession(self.booking, user=self.admin)
        ops.possession_clear_dues(req)
        ops.possession_inspect(req, self.admin, True, "OK")
        ops.possession_record_charges(req, "cash")
        Installment.objects.filter(booking=self.booking, number=1).update(status="pending", paid_amount=0)
        with self.assertRaisesMessage(ValidationError, "fully paid"):
            ops.possession_approve(req, self.admin)


class PossessionViewTests(Base):
    def test_view_flow_and_letter(self):
        self.pay_in_full()
        self.client.login(username="admin1", password="pass12345")
        r = self.client.post(reverse("operations:possession_create"), {"booking": self.booking.pk})
        self.assertEqual(r.status_code, 302)
        req = PossessionRequest.objects.get()
        steps = [("clear_dues", {}), ("inspect", {"result": "pass", "remarks": "ok"}),
                 ("pay_charges", {"method": "cash", "reference": "R1"}), ("approve", {}),
                 ("hand_over", {"received_by_name": "Ali Khan", "received_by_cnic": "",
                                "possession_date": self.today.isoformat(), "notes": ""})]
        for action, data in steps:
            r = self.client.post(reverse("operations:possession_action", args=[req.pk, action]), data)
            self.assertEqual(r.status_code, 302, action)
        req.refresh_from_db()
        self.assertEqual(req.status, "handed_over")
        page = self.client.get(reverse("operations:possession_detail", args=[req.pk]))
        self.assertContains(page, "Possession letter")
        letter = self.client.get(reverse("operations:possession_letter", args=[req.pk]))
        self.assertEqual(letter.status_code, 200)
        self.assertEqual(letter["Content-Type"], "application/pdf")
        self.assertTrue(letter.content.startswith(b"%PDF"))
        self.assertContains(self.client.get(reverse("operations:possession_list")), req.reference)

    def test_letter_not_available_before_handover(self):
        req = ops.create_possession(self.booking, user=self.admin)
        self.client.login(username="admin1", password="pass12345")
        r = self.client.get(reverse("operations:possession_letter", args=[req.pk]))
        self.assertEqual(r.status_code, 302)

    def test_role_permissions(self):
        self.pay_in_full()
        req = ops.create_possession(self.booking, user=self.admin)
        User.objects.create_user("rec", password="pass12345", role="receptionist")
        User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        clear = reverse("operations:possession_action", args=[req.pk, "clear_dues"])
        approve = reverse("operations:possession_action", args=[req.pk, "approve"])
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.post(clear).status_code, 403)          # accountants only record charges
        self.client.login(username="rec", password="pass12345")
        self.assertEqual(self.client.post(approve).status_code, 403)        # approval is for the admin
        self.assertEqual(self.client.post(clear).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "dues_cleared")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("operations:possession_list")).status_code, 403)