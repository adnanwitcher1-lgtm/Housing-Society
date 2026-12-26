from django import forms

from .models import Plot


class PlotForm(forms.ModelForm):
    class Meta:
        model = Plot
        fields = [
            "block", "plot_number", "size_marla", "dimensions", "category", "price", "cost_price", "location",
            "status", "development_status", "possession_status", "owner_name",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"
