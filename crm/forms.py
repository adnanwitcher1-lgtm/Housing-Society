from django import forms

from society.models import Plot

from .models import Lead, phone_digits


class LeadForm(forms.ModelForm):
    assigned_to = forms.ModelChoiceField(queryset=None, required=False, empty_label="- Assign automatically (round-robin) -")

    class Meta:
        model = Lead
        fields = ["name", "phone", "email", "source", "interested_plot", "interested_size", "budget", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3}),
                   "phone": forms.TextInput(attrs={"placeholder": "e.g. 0300-1234567"}),
                   "interested_size": forms.TextInput(attrs={"placeholder": "e.g. 5 Marla"})}

    def __init__(self, *args, team=None, can_assign=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["interested_plot"].queryset = Plot.objects.select_related("block").order_by("plot_number")
        self.fields["interested_plot"].required = False
        self.fields["interested_plot"].label_from_instance = lambda p: f"{p.plot_number} ({p.size_marla} Marla, {p.get_status_display()})"
        if can_assign and team is not None:
            self.fields["assigned_to"].queryset = team
            self.fields["assigned_to"].label_from_instance = lambda u: u.get_full_name() or u.username
        else:
            del self.fields["assigned_to"]
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        if not 10 <= len(phone_digits(phone)) <= 13:
            raise forms.ValidationError("Enter a valid phone number, e.g. 0300-1234567.")
        return phone


class FollowUpForm(forms.Form):
    due_at = forms.DateTimeField(widget=forms.DateTimeInput(attrs={"type": "datetime-local", "class": "input"}, format="%Y-%m-%dT%H:%M"),
                                 input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"])
    note = forms.CharField(max_length=200, required=False, widget=forms.TextInput(attrs={"class": "input", "placeholder": "What to discuss"}))


class VisitForm(forms.Form):
    scheduled_at = forms.DateTimeField(widget=forms.DateTimeInput(attrs={"type": "datetime-local", "class": "input"}, format="%Y-%m-%dT%H:%M"),
                                       input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"])
    plot = forms.ModelChoiceField(queryset=Plot.objects.none(), required=False, empty_label="- Plot to show (optional) -")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plot"].queryset = Plot.objects.filter(status="available").order_by("plot_number")
        self.fields["plot"].widget.attrs["class"] = "input"
