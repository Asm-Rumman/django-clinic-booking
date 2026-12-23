"""Models and booking rules for the clinic app.

All the rules that decide whether a slot can be booked live in
``Appointment.clean()`` so that the public booking form, the admin and the
service function in ``scheduling.py`` enforce exactly the same thing.
"""
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

MIN_SLOT_MINUTES = 10
MAX_SLOT_MINUTES = 120

phone_validator = RegexValidator(
    r"^\+?[0-9][0-9 \-]{6,18}[0-9]$",
    "Enter a phone number of 8 to 20 characters: digits, spaces or dashes "
    "(a leading + is allowed).",
)


def weekend_days():
    """Weekday numbers on which doctors are off (see CLINIC_WEEKEND_DAYS)."""
    return tuple(getattr(settings, "CLINIC_WEEKEND_DAYS", (4, 5)))


def booking_window_days():
    """How many days ahead patients may book (see CLINIC_BOOKING_WINDOW_DAYS)."""
    return int(getattr(settings, "CLINIC_BOOKING_WINDOW_DAYS", 90))


def local_datetime(day, at):
    """An aware datetime for ``day`` at wall-clock time ``at`` in the current time zone."""
    return timezone.make_aware(datetime.combine(day, at))


def normalize_phone(raw):
    """Strip spaces and dashes so one phone number is always stored one way."""
    return "".join(ch for ch in raw if ch not in " -")


class Doctor(models.Model):
    name = models.CharField(max_length=100)
    specialty = models.CharField(max_length=100)
    work_start = models.TimeField(default=time(9, 0), help_text="First appointment starts here.")
    work_end = models.TimeField(default=time(17, 0), help_text="Last appointment must end by this time.")
    slot_minutes = models.PositiveSmallIntegerField(
        default=30,
        validators=[MinValueValidator(MIN_SLOT_MINUTES), MaxValueValidator(MAX_SLOT_MINUTES)],
        help_text="Length of every appointment, in minutes.",
    )
    works_weekends = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, help_text="Untick to stop new bookings.")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"Dr. {self.name} ({self.specialty})"

    @property
    def working_minutes(self):
        return (self.work_end.hour * 60 + self.work_end.minute) - (
            self.work_start.hour * 60 + self.work_start.minute
        )

    def clean(self):
        if self.work_start is None or self.work_end is None:
            return
        if self.work_end <= self.work_start:
            raise ValidationError({"work_end": "Closing time must be after opening time."})
        if self.slot_minutes and self.slot_minutes > self.working_minutes:
            raise ValidationError({"slot_minutes": "An appointment is longer than the working day."})

    def works_on(self, day):
        """True if this doctor sees patients on the given date."""
        if not self.is_active:
            return False
        return day.weekday() not in weekend_days() or self.works_weekends


class Patient(models.Model):
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20, unique=True, validators=[phone_validator])
    email = models.EmailField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.phone})"


class Appointment(models.Model):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    STATUS_CHOICES = [
        (BOOKED, "Booked"),
        (CANCELLED, "Cancelled"),
        (COMPLETED, "Completed"),
    ]

    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name="appointments")
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="appointments")
    start = models.DateTimeField()
    # Copied from the doctor when the appointment is created, so changing a
    # doctor's slot length later does not move existing appointments.
    duration_minutes = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=BOOKED)
    reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Not a database field: lets tests and scripts validate against a fixed
    # "now" instead of the real clock.
    reference_time = None

    class Meta:
        ordering = ["start"]
        constraints = [
            # Hard guarantee, enforced by the database, that a doctor's slot can
            # be held by only one booked appointment (cancelled ones don't count).
            models.UniqueConstraint(
                fields=["doctor", "start"],
                condition=Q(status="booked"),
                name="unique_booked_slot_per_doctor",
            )
        ]

    def __str__(self):
        when = timezone.localtime(self.start).strftime("%Y-%m-%d %H:%M")
        return f"{self.patient.name} with {self.doctor} at {when}"

    @property
    def end(self):
        minutes = self.duration_minutes or self.doctor.slot_minutes
        return self.start + timedelta(minutes=minutes)

    def save(self, *args, **kwargs):
        if self.duration_minutes is None and self.doctor_id:
            self.duration_minutes = self.doctor.slot_minutes
        super().save(*args, **kwargs)

    # -- validation ---------------------------------------------------------
    def clean(self):
        super().clean()
        if not (self.doctor_id and self.patient_id and self.start):
            return  # field-level errors are reported elsewhere
        if self.duration_minutes is None:
            self.duration_minutes = self.doctor.slot_minutes
        if self.status != self.BOOKED:
            return  # cancelled/completed records are history, not claims on a slot

        doctor = self.doctor
        now = self.reference_time or timezone.now()

        # Cheap checks first: they also keep absurd dates (year 9999) away from
        # the date arithmetic below.
        if self._state.adding and self.start <= now:
            raise ValidationError({"start": "Appointments must be booked for a future time."})
        window = booking_window_days()
        if self._state.adding and self.start > now + timedelta(days=window):
            raise ValidationError({"start": f"Appointments can be booked at most {window} days ahead."})

        start = timezone.localtime(self.start)
        end = timezone.localtime(self.end)
        if not doctor.is_active:
            raise ValidationError({"start": f"{doctor} is not accepting appointments."})
        if not doctor.works_on(start.date()):
            raise ValidationError({"start": f"{doctor} does not see patients on {start:%A}."})

        opens = local_datetime(start.date(), doctor.work_start)
        closes = local_datetime(start.date(), doctor.work_end)
        if start < opens or end > closes:
            raise ValidationError(
                {"start": f"Outside working hours ({doctor.work_start:%H:%M}-{doctor.work_end:%H:%M})."}
            )
        if int((start - opens).total_seconds()) % (self.duration_minutes * 60):
            raise ValidationError(
                {"start": f"Appointments start on a {self.duration_minutes}-minute grid "
                          f"from {doctor.work_start:%H:%M}."}
            )
        self._check_overlaps()

    def _check_overlaps(self):
        """Reject a clash with another booked appointment of this doctor or patient."""
        nearby = (
            Appointment.objects.filter(
                status=self.BOOKED,
                start__lt=self.end,
                start__gt=self.start - timedelta(minutes=MAX_SLOT_MINUTES),
            )
            .filter(Q(doctor_id=self.doctor_id) | Q(patient_id=self.patient_id))
            .exclude(pk=self.pk)
            .select_related("doctor")
        )
        clashes = [other for other in nearby if other.end > self.start]
        if any(other.doctor_id == self.doctor_id for other in clashes):
            raise ValidationError({"start": "That time slot is already booked."})
        if clashes:
            raise ValidationError({"start": "The patient already has another appointment at that time."})

    # -- actions --------------------------------------------------------------
    def cancel(self, now=None):
        """Cancel a booked, future appointment and free its slot."""
        now = now or timezone.now()
        if self.status != self.BOOKED:
            raise ValidationError("Only booked appointments can be cancelled.")
        if self.start <= now:
            raise ValidationError("Appointments that have already started cannot be cancelled.")
        self.status = self.CANCELLED
        self.save(update_fields=["status"])
