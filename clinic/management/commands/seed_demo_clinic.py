"""Create a few invented doctors, patients and appointments for trying the app."""
from datetime import time, timedelta

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from clinic.models import Appointment, Doctor, Patient
from clinic.scheduling import available_slots, book_appointment

DOCTORS = [
    {"name": "Rahman", "specialty": "Cardiology", "work_start": time(9, 0), "work_end": time(17, 0), "slot_minutes": 30},
    {"name": "Akter", "specialty": "Pediatrics", "work_start": time(10, 0), "work_end": time(16, 0), "slot_minutes": 20},
    {"name": "Hossain", "specialty": "General Medicine", "work_start": time(8, 0), "work_end": time(14, 0), "slot_minutes": 15, "works_weekends": True},
]

# Invented people; the 555-01xx numbers are reserved for fiction.
PATIENTS = [
    ("Demo Patient One", "555-0101"),
    ("Demo Patient Two", "555-0102"),
    ("Demo Patient Three", "555-0103"),
    ("Demo Patient Four", "555-0104"),
    ("Demo Patient Five", "555-0105"),
    ("Demo Patient Six", "555-0106"),
]


class Command(BaseCommand):
    help = "Load demo doctors, patients and upcoming appointments (safe to run twice)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete all appointments, patients and doctors first.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            Appointment.objects.all().delete()
            Patient.objects.all().delete()
            Doctor.objects.all().delete()
        elif Doctor.objects.exists():
            self.stdout.write("Doctors already exist; nothing changed. Use --reset to rebuild the demo data.")
            return

        doctors = [Doctor.objects.create(**data) for data in DOCTORS]
        patients = [Patient.objects.create(name=n, phone=p) for n, p in PATIENTS]

        today = timezone.localdate()
        booked = 0
        for index, patient in enumerate(patients):
            doctor = doctors[index % len(doctors)]
            for offset in range(1, 11):  # first day within 10 days that has a free slot
                free = available_slots(doctor, today + timedelta(days=offset))
                if not free:
                    continue
                try:
                    book_appointment(
                        doctor=doctor,
                        patient=patient,
                        start=free[(index * 3) % len(free)],
                        reason="Demo appointment",
                    )
                except ValidationError:
                    continue
                booked += 1
                break

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {len(doctors)} doctors, {len(patients)} patients and {booked} appointments."
            )
        )
