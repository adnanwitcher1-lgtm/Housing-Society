from django import forms
from django.utils import timezone

from .models import Account


class _AccountChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.label


def _style(form):
    for field in form.fields.values():
        field.widget.attrs.setdefault("class", "input")


class VoucherForm(forms.Form):
    KINDS = [("receipt", "Receipt (money in)"), ("payment", "Payment (money out)"),
             ("transfer", "Transfer between cash and bank")]

    kind = forms.ChoiceField(choices=KINDS, label="Voucher type")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), label="Date")
    amount = forms.IntegerField(min_value=1, label="Amount (PKR)")
    account = _AccountChoice(queryset=Account.objects.none(),
                             label="Account (income, expense, or the destination of a transfer)")
    money_account = _AccountChoice(queryset=Account.objects.none(),
                                   label="Cash / bank account (where the money goes in or comes out)")
    memo = forms.CharField(max_length=200, label="Description")
    party = forms.CharField(max_length=150, required=False, label="Received from / paid to")
    reference = forms.CharField(max_length=80, required=False, label="Cheque / invoice no.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = Account.objects.filter(is_active=True)
        self.fields["account"].queryset = active
        self.fields["money_account"].queryset = active.exclude(kind="")
        self.fields["date"].initial = timezone.localdate()
        _style(self)


class AccountForm(forms.Form):
    code = forms.CharField(max_length=10)
    name = forms.CharField(max_length=100)
    account_type = forms.ChoiceField(choices=Account.Type.choices, label="Type")
    kind = forms.ChoiceField(choices=[("", "Not a cash/bank account")] + list(Account.Kind.choices),
                             required=False, label="Cash / bank")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)