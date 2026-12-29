from django import forms

from society.models import Plot

from .models import Booking, Customer
from .services import clean_note_number


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        exclude = ["user", "created_at"]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 2}),
            "cnic_document": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
            "nominee_cnic_document": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
            "photo": forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png"}),
            "nominee_photo": forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png"}),
            "date_of_birth": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Both photographs are printed on the sales contract. A saved photo does not have to be uploaded again.
        for name in ("photo", "nominee_photo"):
            self.fields[name].required = True
        for name, field in self.fields.items():
            if not isinstance(field.widget, forms.ClearableFileInput):
                field.widget.attrs.setdefault("class", "input")


class BookingForm(forms.ModelForm):
    class Meta:
        model = Booking
        fields = [
            "customer", "plot", "booking_date", "total_price", "discount", "booking_amount",
            "down_payment", "plan_type", "interval_months", "num_installments", "first_due_date", "note_number", "notes",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def clean_note_number(self):
        return clean_note_number(self.cleaned_data.get("note_number"), self.instance.pk)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plot"].queryset = Plot.objects.filter(status=Plot.Status.AVAILABLE).select_related("block")
        self.fields["interval_months"].required = False
        for name in ("booking_date", "first_due_date"):
            self.fields[name].widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")

    def clean(self):
        data = super().clean()
        total = data.get("total_price")
        if total is None:
            return data

        discount = data.get("discount") or 0
        if discount > total:
            self.add_error("discount", "Discount cannot be more than the total price.")
            return data
        net_price = total - discount

        initial_paid = (data.get("booking_amount") or 0) + (data.get("down_payment") or 0)
        if initial_paid > net_price:
            self.add_error("down_payment", "Booking amount + down payment cannot be more than the net price.")
            return data

        plan = data.get("plan_type")
        if plan in Booking.PLAN_INTERVALS:
            data["interval_months"] = Booking.PLAN_INTERVALS[plan]
        elif not data.get("interval_months"):
            self.add_error("interval_months", "Enter the gap between installments (in months) for a custom plan.")

        if net_price - initial_paid > 0 and not data.get("num_installments"):
            self.add_error("num_installments", "Enter the number of installments.")

        due, booked = data.get("first_due_date"), data.get("booking_date")
        if due and booked and due < booked:
            self.add_error("first_due_date", "First due date cannot be before the booking date.")
        return data