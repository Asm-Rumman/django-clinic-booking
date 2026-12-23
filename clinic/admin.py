"""Admin configuration: staff manage doctors, patients and appointments here."""
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Appointment, Doctor, Patient


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ("name", "specialty", "work_start", "work_end", "slot_minutes", "is_active")
    list_filter = ("is_active", "works_weekends")
    search_fields = ("name", "specialty")


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "email")
    search_fields = ("name", "phone", "email")


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("start", "doctor", "patient", "status", "reason")
    list_filter = ("status", "doctor")
    search_fields = ("patient__name", "patient__phone", "doctor__name")
    date_hierarchy = "start"
    actions = ["cancel_selected", "mark_completed"]

    @admin.action(description="Cancel selected future appointments")
    def cancel_selected(self, request, queryset):
        cancelled = 0
        for appointment in queryset:
            try:
                appointment.cancel()
            except ValidationError as exc:
                self.message_user(request, f"{appointment}: {' '.join(exc.messages)}", messages.WARNING)
            else:
                cancelled += 1
        self.message_user(request, f"{cancelled} appointment(s) cancelled.")

    @admin.action(description="Mark selected booked appointments as completed")
    def mark_completed(self, request, queryset):
        # Only appointments that have already started can be completed.
        updated = queryset.filter(
            status=Appointment.BOOKED, start__lte=timezone.now()
        ).update(status=Appointment.COMPLETED)
        self.message_user(request, f"{updated} appointment(s) marked completed.")
