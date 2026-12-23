"""Tests for the booking rules, the slot logic, the views and the seed command.

Service-level tests pin the clock (``NOW``) so they give the same result on any
day. View tests use the real clock but only pick dates a few days ahead.
"""
from datetime import date, time, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Appointment, Doctor, Patient, local_datetime
from .scheduling import available_slots, book_appointment, day_schedule, day_slots

MONDAY = date(2027, 1, 4)     # a working day
FRIDAY = date(2027, 1, 8)     # weekend in the default settings (Fri/Sat)
NOW = local_datetime(date(2027, 1, 3), time(12, 0))  # the Sunday before


def at(day, hour, minute=0):
    return local_datetime(day, time(hour, minute))


def next_workday(offset=2):
    """A real-calendar working day at least ``offset`` days from today."""
    day = timezone.localdate() + timedelta(days=offset)
    while day.weekday() in (4, 5):
        day += timedelta(days=1)
    return day


def make_doctor(**kwargs):
    defaults = {"name": "Rahman", "specialty": "Cardiology"}
    defaults.update(kwargs)
    return Doctor.objects.create(**defaults)


def make_patient(name="Demo Patient", phone="555-0101"):
    return Patient.objects.create(name=name, phone=phone)


def book(doctor, patient, start, now=NOW):
    return book_appointment(doctor=doctor, patient=patient, start=start, now=now)


def messages_of(exc):
    return " ".join(exc.messages)


class DoctorModelTests(TestCase):
    def test_closing_time_must_follow_opening_time(self):
        doctor = Doctor(name="A", specialty="B", work_start=time(17, 0), work_end=time(9, 0))
        with self.assertRaises(ValidationError):
            doctor.full_clean()

    def test_slot_cannot_be_longer_than_the_working_day(self):
        doctor = Doctor(
            name="A", specialty="B", work_start=time(9, 0), work_end=time(9, 30), slot_minutes=60
        )
        with self.assertRaises(ValidationError):
            doctor.full_clean()

    def test_valid_doctor_passes(self):
        Doctor(name="A", specialty="B").full_clean()


class SlotTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.patient = make_patient()

    def test_default_day_has_sixteen_half_hour_slots(self):
        slots = day_slots(self.doctor, MONDAY)
        self.assertEqual(len(slots), 16)
        self.assertEqual(slots[0], at(MONDAY, 9, 0))
        self.assertEqual(slots[-1], at(MONDAY, 16, 30))

    def test_custom_slot_length(self):
        doctor = make_doctor(name="Akter", slot_minutes=20)
        self.assertEqual(len(day_slots(doctor, MONDAY)), 24)

    def test_no_slots_on_the_weekend(self):
        self.assertEqual(day_slots(self.doctor, FRIDAY), [])

    def test_weekend_doctor_works_on_weekends(self):
        doctor = make_doctor(name="Hossain", works_weekends=True)
        self.assertEqual(len(day_slots(doctor, FRIDAY)), 16)

    def test_inactive_doctor_has_no_slots(self):
        self.doctor.is_active = False
        self.doctor.save()
        self.assertEqual(day_slots(self.doctor, MONDAY), [])

    def test_booked_slot_is_unavailable_until_cancelled(self):
        appointment = book(self.doctor, self.patient, at(MONDAY, 10, 0))
        self.assertNotIn(at(MONDAY, 10, 0), available_slots(self.doctor, MONDAY, now=NOW))
        states = {s.label: s.state for s in day_schedule(self.doctor, MONDAY, now=NOW)}
        self.assertEqual(states["10:00"], "booked")
        appointment.cancel(now=NOW)
        self.assertIn(at(MONDAY, 10, 0), available_slots(self.doctor, MONDAY, now=NOW))

    def test_slots_that_have_started_are_marked_past(self):
        now = at(MONDAY, 11, 0)
        free = available_slots(self.doctor, MONDAY, now=now)
        self.assertEqual(free[0], at(MONDAY, 11, 30))
        self.assertEqual(len(free), 11)
        states = {s.label: s.state for s in day_schedule(self.doctor, MONDAY, now=now)}
        self.assertEqual(states["11:00"], "past")


class BookingRuleTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.patient = make_patient()

    def assertRejected(self, start, text, patient=None, doctor=None):
        with self.assertRaises(ValidationError) as ctx:
            book(doctor or self.doctor, patient or self.patient, start)
        self.assertIn(text, messages_of(ctx.exception))
        return ctx.exception

    def test_valid_booking_is_saved_with_the_doctors_slot_length(self):
        appointment = book(self.doctor, self.patient, at(MONDAY, 9, 0))
        self.assertEqual(appointment.status, Appointment.BOOKED)
        self.assertEqual(appointment.duration_minutes, 30)
        self.assertEqual(appointment.end, at(MONDAY, 9, 30))

    def test_past_time_rejected(self):
        self.assertRejected(at(date(2027, 1, 2), 10, 0), "future")

    def test_booking_beyond_the_window_rejected(self):
        far_monday = date(2027, 8, 2)  # about 7 months after NOW, a working day
        self.assertRejected(at(far_monday, 10, 0), "days ahead")

    @override_settings(CLINIC_BOOKING_WINDOW_DAYS=400)
    def test_window_is_configurable(self):
        appointment = book(self.doctor, self.patient, at(date(2027, 8, 2), 10, 0))
        self.assertEqual(appointment.status, Appointment.BOOKED)

    def test_absurd_dates_are_rejected_cleanly_not_with_a_crash(self):
        self.assertRejected(at(date(9999, 12, 31), 10, 0), "days ahead")

    def test_time_off_the_slot_grid_rejected(self):
        self.assertRejected(at(MONDAY, 10, 15), "grid")

    def test_before_opening_rejected(self):
        self.assertRejected(at(MONDAY, 8, 30), "working hours")

    def test_last_slot_ok_but_running_past_closing_rejected(self):
        book(self.doctor, self.patient, at(MONDAY, 16, 30))
        self.assertRejected(at(MONDAY, 17, 0), "working hours", patient=make_patient("Two", "555-0102"))

    def test_weekend_rejected(self):
        self.assertRejected(at(FRIDAY, 10, 0), "does not see patients")

    def test_inactive_doctor_rejected(self):
        self.doctor.is_active = False
        self.doctor.save()
        self.assertRejected(at(MONDAY, 10, 0), "not accepting")

    def test_double_booking_the_same_doctor_rejected(self):
        book(self.doctor, self.patient, at(MONDAY, 10, 0))
        other = make_patient("Other Patient", "555-0102")
        self.assertRejected(at(MONDAY, 10, 0), "already booked", patient=other)

    def test_cancelled_slot_can_be_booked_again(self):
        first = book(self.doctor, self.patient, at(MONDAY, 10, 0))
        first.cancel(now=NOW)
        other = make_patient("Other Patient", "555-0102")
        second = book(self.doctor, other, at(MONDAY, 10, 0))
        self.assertEqual(second.status, Appointment.BOOKED)

    def test_patient_cannot_be_in_two_places_at_once(self):
        book(self.doctor, self.patient, at(MONDAY, 10, 0))
        other_doctor = make_doctor(name="Akter", specialty="Pediatrics")
        self.assertRejected(
            at(MONDAY, 10, 0), "another appointment", doctor=other_doctor
        )

    def test_back_to_back_appointments_are_allowed(self):
        book(self.doctor, self.patient, at(MONDAY, 10, 0))
        book(self.doctor, self.patient, at(MONDAY, 10, 30))
        self.assertEqual(Appointment.objects.count(), 2)

    def test_overlap_between_different_slot_lengths_detected(self):
        # A 60-minute doctor holds 10:00-11:00; a 15-minute doctor starting 10:45 overlaps it.
        long_doctor = make_doctor(name="Long", slot_minutes=60)
        short_doctor = make_doctor(name="Short", slot_minutes=15)
        book(long_doctor, self.patient, at(MONDAY, 10, 0))
        self.assertRejected(at(MONDAY, 10, 45), "another appointment", doctor=short_doctor)

    def test_database_constraint_blocks_duplicates_even_without_validation(self):
        kwargs = dict(doctor=self.doctor, start=at(MONDAY, 10, 0), duration_minutes=30)
        Appointment.objects.create(patient=self.patient, **kwargs)
        other = make_patient("Other Patient", "555-0102")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Appointment.objects.create(patient=other, **kwargs)

    def test_cancel_future_appointment(self):
        appointment = book(self.doctor, self.patient, at(MONDAY, 10, 0))
        appointment.cancel(now=NOW)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.CANCELLED)

    def test_cannot_cancel_after_it_started_or_twice(self):
        appointment = book(self.doctor, self.patient, at(MONDAY, 10, 0))
        with self.assertRaises(ValidationError):
            appointment.cancel(now=at(MONDAY, 10, 5))
        appointment.cancel(now=NOW)
        with self.assertRaises(ValidationError):
            appointment.cancel(now=NOW)


class PublicViewTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.day = next_workday()
        self.start = at(self.day, 10, 0)
        self.start_value = "%sT10:00" % self.day.isoformat()

    def post_booking(self, **overrides):
        data = {"start": self.start_value, "name": "Test Person", "phone": "555-0199",
                "email": "", "reason": "Check-up"}
        data.update(overrides)
        return self.client.post(reverse("clinic:book", args=[self.doctor.pk]), data)

    def test_doctor_list_shows_only_active_doctors(self):
        make_doctor(name="Hidden", is_active=False)
        response = self.client.get(reverse("clinic:doctor_list"))
        self.assertContains(response, "Rahman")
        self.assertNotContains(response, "Hidden")

    def test_schedule_page_lists_free_slots_and_hides_patient_names(self):
        make_patient("Secret Name", "555-0150")
        book_appointment(doctor=self.doctor, patient=Patient.objects.get(name="Secret Name"),
                         start=self.start)
        url = reverse("clinic:schedule", args=[self.doctor.pk])
        response = self.client.get(url, {"date": self.day.isoformat()})
        self.assertContains(response, 'class="slot available"')
        self.assertContains(response, "slot booked")
        self.assertNotContains(response, "Secret Name")

    def test_schedule_with_bad_date_falls_back_to_today(self):
        response = self.client.get(reverse("clinic:schedule", args=[self.doctor.pk]), {"date": "nonsense"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "not understood")

    def test_schedule_for_unknown_doctor_is_404(self):
        self.assertEqual(self.client.get(reverse("clinic:schedule", args=[9999])).status_code, 404)

    def test_extreme_dates_never_cause_a_server_error(self):
        schedule_url = reverse("clinic:schedule", args=[self.doctor.pk])
        book_url = reverse("clinic:book", args=[self.doctor.pk])
        for value in ("9999-12-31", "0001-01-01", "2020-01-01", "2999-01-01"):
            response = self.client.get(schedule_url, {"date": value})
            self.assertEqual(response.status_code, 200, value)
        for value in ("9999-12-31T10:00", "0001-01-01T10:00", "2999-01-01T10:00"):
            self.assertEqual(self.client.get(book_url, {"start": value}).status_code, 302, value)
            response = self.post_booking(start=value)
            self.assertEqual(response.status_code, 200, value)
        self.assertEqual(Appointment.objects.count(), 0)

    def test_schedule_hides_next_link_at_the_end_of_the_window(self):
        last = timezone.localdate() + timedelta(days=90)
        response = self.client.get(
            reverse("clinic:schedule", args=[self.doctor.pk]), {"date": last.isoformat()}
        )
        self.assertNotContains(response, "Next day")

    def test_book_page_prefills_the_chosen_slot(self):
        response = self.client.get(reverse("clinic:book", args=[self.doctor.pk]), {"start": self.start_value})
        self.assertContains(response, 'value="%s"' % self.start_value)

    def test_book_page_redirects_when_slot_is_not_available(self):
        make_patient("Someone", "555-0150")
        book_appointment(doctor=self.doctor, patient=Patient.objects.get(name="Someone"), start=self.start)
        response = self.client.get(reverse("clinic:book", args=[self.doctor.pk]), {"start": self.start_value})
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse("clinic:book", args=[self.doctor.pk]), {"start": "garbage"})
        self.assertEqual(response.status_code, 302)

    def test_booking_creates_patient_and_appointment(self):
        response = self.post_booking()
        self.assertEqual(response.status_code, 302)
        appointment = Appointment.objects.get()
        self.assertEqual(appointment.start, self.start)
        self.assertEqual(appointment.patient.phone, "5550199")

    def test_booking_a_taken_slot_shows_an_error_and_saves_nothing(self):
        self.post_booking()
        response = self.post_booking(name="Another Person", phone="555-0188")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already booked")
        self.assertEqual(Appointment.objects.count(), 1)

    def test_same_phone_reuses_the_patient_record(self):
        self.post_booking()
        later = "%sT11:00" % self.day.isoformat()
        self.post_booking(start=later, phone="555 0199", name="Name Typed Differently")
        self.assertEqual(Patient.objects.count(), 1)
        self.assertEqual(Appointment.objects.count(), 2)

    def test_invalid_phone_is_rejected(self):
        response = self.post_booking(phone="abc")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Appointment.objects.count(), 0)


class StaffViewTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.patient = make_patient()
        self.day = next_workday()
        self.appointment = book_appointment(
            doctor=self.doctor, patient=self.patient, start=at(self.day, 10, 0)
        )
        user_model = get_user_model()
        self.staff = user_model.objects.create_user("staff", password="x", is_staff=True)

    def test_appointment_list_requires_staff(self):
        response = self.client.get(reverse("clinic:appointment_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

    def test_staff_sees_appointments_with_patient_details(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("clinic:appointment_list"))
        self.assertContains(response, "Demo Patient")
        self.assertContains(response, "555-0101")

    def test_status_filter(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("clinic:appointment_list"), {"status": "cancelled"})
        self.assertNotContains(response, "Demo Patient")

    def test_cancel_requires_post_and_staff(self):
        url = reverse("clinic:cancel_appointment", args=[self.appointment.pk])
        self.assertEqual(self.client.post(url).status_code, 302)  # anonymous: sent to login
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, Appointment.BOOKED)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_staff_can_cancel_and_the_slot_is_freed(self):
        self.client.force_login(self.staff)
        url = reverse("clinic:cancel_appointment", args=[self.appointment.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, Appointment.CANCELLED)
        self.assertIn(at(self.day, 10, 0), available_slots(self.doctor, self.day))


class AdminTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.patient = make_patient()
        self.day = next_workday()
        self.admin = get_user_model().objects.create_superuser("boss", "b@example.com", "x")
        self.client.force_login(self.admin)

    def form_data(self, hour=10):
        start = at(self.day, hour, 0)
        local = timezone.localtime(start)
        return {
            "doctor": self.doctor.pk,
            "patient": self.patient.pk,
            "start_0": local.strftime("%Y-%m-%d"),
            "start_1": local.strftime("%H:%M:%S"),
            "status": Appointment.BOOKED,
            "reason": "",
        }

    def test_admin_pages_load(self):
        for name in ("clinic_doctor_changelist", "clinic_patient_changelist",
                     "clinic_appointment_changelist", "clinic_appointment_add"):
            self.assertEqual(self.client.get(reverse("admin:" + name)).status_code, 200, name)

    def test_admin_enforces_the_booking_rules(self):
        add_url = reverse("admin:clinic_appointment_add")
        self.assertEqual(self.client.post(add_url, self.form_data()).status_code, 302)
        other = make_patient("Other Patient", "555-0102")
        data = self.form_data()
        data["patient"] = other.pk
        response = self.client.post(add_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already booked")
        self.assertEqual(Appointment.objects.count(), 1)

    def test_admin_cancel_action_frees_the_slot(self):
        appointment = book_appointment(
            doctor=self.doctor, patient=self.patient, start=at(self.day, 10, 0)
        )
        response = self.client.post(
            reverse("admin:clinic_appointment_changelist"),
            {"action": "cancel_selected", "_selected_action": [appointment.pk]},
        )
        self.assertEqual(response.status_code, 302)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.CANCELLED)

    def test_admin_mark_completed_only_affects_started_appointments(self):
        future = book_appointment(doctor=self.doctor, patient=self.patient, start=at(self.day, 10, 0))
        self.client.post(
            reverse("admin:clinic_appointment_changelist"),
            {"action": "mark_completed", "_selected_action": [future.pk]},
        )
        future.refresh_from_db()
        self.assertEqual(future.status, Appointment.BOOKED)


class SeedCommandTests(TestCase):
    def run_seed(self, *args):
        out = StringIO()
        call_command("seed_demo_clinic", *args, stdout=out)
        return out.getvalue()

    def test_seed_creates_demo_data(self):
        self.run_seed()
        self.assertEqual(Doctor.objects.count(), 3)
        self.assertEqual(Patient.objects.count(), 6)
        self.assertGreater(Appointment.objects.count(), 0)

    def test_seed_is_safe_to_run_twice_and_reset_rebuilds(self):
        self.run_seed()
        output = self.run_seed()
        self.assertIn("already exist", output)
        self.assertEqual(Doctor.objects.count(), 3)
        self.run_seed("--reset")
        self.assertEqual(Doctor.objects.count(), 3)
        self.assertEqual(Patient.objects.count(), 6)
