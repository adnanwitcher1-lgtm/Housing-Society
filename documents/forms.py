import os

from django import forms

from .models import SocietyDocument


class SocietyDocumentForm(forms.ModelForm):
    class Meta:
        model = SocietyDocument
        fields = ["title", "category", "file", "issued_on", "expires_on", "notes"]
        widgets = {
            "issued_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "expires_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "file": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
        }
        labels = {"file": "File (PDF, JPG or PNG)", "issued_on": "Issued on (optional)",
                  "expires_on": "Expires on (optional)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")

    def save(self, commit=True):
        doc = super().save(commit=False)
        upload = self.cleaned_data.get("file")
        if upload is not None:
            doc.original_name = os.path.basename(upload.name)[:150]
        if commit:
            doc.save()
        return doc