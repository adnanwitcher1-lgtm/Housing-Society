from django import forms

from sales.models import Booking, Customer, cnic_validator

from .models import Complaint, Visitor


class StyledMixin:
    def _style(self):
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")


class ComplaintUpdateForm(forms.Form):
    status = forms.ChoiceField(choices=Complaint.Status.choices)
    priority = forms.ChoiceField(choices=Complaint.Priority.choices, required=False)
    assigned_to = forms.ModelChoiceField(queryset=None, required=False, empty_label="- Unassigned -")
    remarks = forms.CharField(widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Work done / resolution remarks"}), required=False)

    def __init__(self, *args, staff_qs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = staff_qs
        self.fields["assigned_to"].label_from_instance = lambda u: u.get_full_name() or u.username
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"


class VisitorForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Visitor
        fields = ["visitor_name", "cnic", "phone", "vehicle_no", "purpose", "host"]
        labels = {"host": "Visiting resident"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["host"].queryset = Customer.objects.order_by("full_name")
        self.fields["host"].empty_label = "- Office / no resident -"
        self.fields["cnic"].widget.attrs["placeholder"] = "33100-1234567-1"
        self._style()


class TransferRequestForm(StyledMixin, forms.Form):
    booking = forms.ModelChoiceField(queryset=Booking.objects.none(), label="Booking / plot to transfer")
    new_owner_name = forms.CharField(max_length=150, label="New owner full name")
    new_owner_cnic = forms.CharField(max_length=15, validators=[cnic_validator], label="New owner CNIC",
                                     help_text="e.g. 33100-1234567-1")
    new_owner_phone = forms.CharField(max_length=20, label="New owner phone")
    new_owner_address = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False, label="New owner address")
    reason = forms.CharField(max_length=200, required=False, label="Reason for transfer")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["booking"].queryset = Booking.objects.filter(status=Booking.Status.CONFIRMED).select_related("customer", "plot")
        self._style()

    def clean(self):
        data = super().clean()
        booking, cnic = data.get("booking"), data.get("new_owner_cnic")
        if booking and cnic:
            if cnic == booking.customer.cnic:
                self.add_error("new_owner_cnic", "This is the current owner's CNIC.")
            existing = Customer.objects.filter(cnic=cnic).first()
            if existing and data.get("new_owner_name") and existing.full_name.strip().lower() != data["new_owner_name"].strip().lower():
                self.add_error("new_owner_name", f"This CNIC is already registered to {existing.full_name}. Use the same name.")
        return data
