"""Forms for the public booking page."""
from django import forms

from .models import normalize_phone, phone_validator


class BookingForm(forms.Form):
    # Filled from the slot the patient clicked; local time, e.g. 2027-01-04T10:30
    start = forms.DateTimeField(widget=forms.HiddenInput)
    name = forms.CharField(max_length=100, label="Full name")
    phone = forms.CharField(max_length=20, validators=[phone_validator])
    email = forms.EmailField(required=False, label="Email (optional)")
    reason = forms.CharField(
        max_length=200,
        required=False,
        label="Reason for visit (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])
