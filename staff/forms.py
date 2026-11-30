from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from . import services
from .models import Department, Designation, Employee, LeaveRequest

User = get_user_model()


def _style(form):
    for field in form.fields.values():
        field.widget.attrs.setdefault("class", "input")


def _date():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = ["full_name", "cnic", "phone", "email", "address", "date_of_birth", "emergency_name",
                  "emergency_phone", "department", "designation", "join_date", "basic_salary", "user", "notes"]
        widgets = {"date_of_birth": _date(), "join_date": _date(), "notes": forms.Textarea(attrs={"rows": 2})}
        labels = {"user": "Linked login (optional)", "basic_salary": "Basic salary (PKR per month)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance
        self.fields["department"].queryset = Department.objects.filter(Q(is_active=True) | Q(pk=current.department_id))
        self.fields["designation"].queryset = (Designation.objects.filter(Q(is_active=True) | Q(pk=current.designation_id))
                                               .select_related("department"))
        self.fields["user"].queryset = User.objects.filter(
            Q(employee_profile__isnull=True) | Q(pk=current.user_id)).order_by("username")
        _style(self)


class LeaveForm(forms.Form):
    employee = forms.ModelChoiceField(queryset=Employee.objects.none())
    kind = forms.ChoiceField(choices=LeaveRequest.Kind.choices, label="Kind of leave")
    start_date = forms.DateField(widget=_date())
    end_date = forms.DateField(widget=_date())
    reason = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = Employee.objects.filter(status=Employee.Status.ACTIVE).order_by("full_name")
        _style(self)