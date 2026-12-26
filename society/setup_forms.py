from django import forms

from .models import Block, Phase, Society


class StyledForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")


class SocietyForm(StyledForm):
    class Meta:
        model = Society
        fields = ["name", "logo", "address", "registration_no", "phone", "email", "rules"]
        widgets = {"rules": forms.Textarea(attrs={"rows": 5})}


class PhaseForm(StyledForm):
    class Meta:
        model = Phase
        fields = ["name"]

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = Phase.objects.filter(society=self.instance.society, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("A phase with this name already exists.")
        return name


class BlockForm(StyledForm):
    class Meta:
        model = Block
        fields = ["phase", "name", "sector"]

    def __init__(self, *args, society=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phase"].queryset = Phase.objects.filter(society=society) if society else Phase.objects.none()
        self.fields["phase"].empty_label = None

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean(self):
        data = super().clean()
        phase, name = data.get("phase"), data.get("name")
        if phase and name:
            clash = Block.objects.filter(phase=phase, name__iexact=name).exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error("name", "This phase already has a block with that name.")
        return data
