from django import forms

from operations.models import Complaint, GatePass


class ComplaintForm(forms.ModelForm):
    class Meta:
        model = Complaint
        fields = ["category", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3, "placeholder": "Describe the issue..."})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"


class GatePassForm(forms.ModelForm):
    class Meta:
        model = GatePass
        fields = ["guest_name", "vehicle_no", "visit_date"]
        widgets = {
            "guest_name": forms.TextInput(attrs={"placeholder": "e.g. Ahmed Khan"}),
            "vehicle_no": forms.TextInput(attrs={"placeholder": "e.g. LEA-1234"}),
            "visit_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"
        self.fields["vehicle_no"].required = False
