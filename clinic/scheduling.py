"""Service layer: slot generation and booking.

Views and the seed command call these functions instead of touching the
models directly, so there is one place that knows how slots work.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Appointment, Patient, local_datetime, normalize_phone

AVAILABLE = "available"
BOOKED = "booked"
PAST = "past"


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime
    state: str

    @property
    def label(self):
        return timezone.localtime(self.start).strftime("%H:%M")

    @property
    def value(self):
        """Local ``YYYY-MM-DDTHH:MM`` string used in the booking link."""
        return timezone.localtime(self.start).strftime("%Y-%m-%dT%H:%M")


def day_slots(doctor, day):
    """Every slot start the doctor offers on ``day`` (empty on days off)."""
    if not doctor.works_on(day):
        return []
    step = timedelta(minutes=doctor.slot_minutes)
    cursor = local_datetime(day, doctor.work_start)
    closes = local_datetime(day, doctor.work_end)
    starts = []
    while cursor + step <= closes:
        starts.append(cursor)
        cursor += step
    return starts


def day_schedule(doctor, day, now=None):
    """The day's slots with a state each: available, booked or past."""
    now = now or timezone.now()
    step = timedelta(minutes=doctor.slot_minutes)
    midnight = local_datetime(day, time(0, 0))
    taken = set(
        Appointment.objects.filter(
            doctor=doctor,
            status=Appointment.BOOKED,
            start__gte=midnight,
            start__lt=midnight + timedelta(days=1),
        ).values_list("start", flat=True)
    )
    schedule = []
    for start in day_slots(doctor, day):
        if start in taken:
            state = BOOKED
        elif start <= now:
            state = PAST
        else:
            state = AVAILABLE
        schedule.append(Slot(start=start, end=start + step, state=state))
    return schedule


def available_slots(doctor, day, now=None):
    """Start times a patient can still book on ``day``."""
    return [slot.start for slot in day_schedule(doctor, day, now) if slot.state == AVAILABLE]


def get_or_create_patient(*, name, phone, email=""):
    """Patients are identified by phone number; an existing record is reused as is."""
    patient, _created = Patient.objects.get_or_create(
        phone=normalize_phone(phone),
        defaults={"name": name, "email": email},
    )
    return patient


def book_appointment(*, doctor, patient, start, reason="", now=None):
    """Validate every booking rule, then save. Raises ValidationError on any problem.

    ``now`` exists so tests can pin the clock. The database constraint is the
    last line of defence if two people grab a slot at the same moment.
    """
    appointment = Appointment(
        doctor=doctor,
        patient=patient,
        start=start,
        reason=reason,
        duration_minutes=doctor.slot_minutes,
    )
    appointment.reference_time = now
    appointment.full_clean()
    try:
        with transaction.atomic():
            appointment.save()
    except IntegrityError as exc:
        raise ValidationError("That time slot was just taken. Please choose another.") from exc
    return appointment
