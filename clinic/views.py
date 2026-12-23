"""Views: public booking pages and a small staff-only management area."""
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from .forms import BookingForm
from .models import Appointment, Doctor, booking_window_days
from .scheduling import available_slots, book_appointment, day_schedule, get_or_create_patient


def _schedule_url(doctor, day):
    return f"{reverse('clinic:schedule', args=[doctor.pk])}?{urlencode({'date': day.isoformat()})}"


def _day_range():
    """Dates the schedule page will show: a year back up to the booking window."""
    today = timezone.localdate()
    return today - timedelta(days=366), today + timedelta(days=booking_window_days())


def _parse_start(raw):
    """Parse a ``YYYY-MM-DDTHH:MM`` string into an aware local datetime, or None.

    Returns None for anything unparsable or outside the bookable range, so
    nonsense such as year 9999 never reaches the date arithmetic.
    """
    try:
        parsed = parse_datetime(raw or "")
        if parsed is None:
            return None
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed)
        now = timezone.now()
        window = timedelta(days=booking_window_days() + 1)
        if not (now - timedelta(days=1) <= parsed <= now + window):
            return None
        return parsed
    except (ValueError, OverflowError):
        return None


def doctor_list(request):
    doctors = Doctor.objects.filter(is_active=True)
    return render(request, "clinic/doctor_list.html", {"doctors": doctors})


def schedule(request, doctor_id):
    doctor = get_object_or_404(Doctor, pk=doctor_id, is_active=True)
    today = timezone.localdate()
    first_day, last_day = _day_range()
    day = today
    raw = request.GET.get("date", "")
    if raw:
        try:
            requested = date.fromisoformat(raw)
        except ValueError:
            requested = None
        if requested is not None and first_day <= requested <= last_day:
            day = requested
        else:
            messages.warning(
                request,
                "That date was not understood or is outside the booking window, so today is shown.",
            )
    context = {
        "doctor": doctor,
        "day": day,
        "slots": day_schedule(doctor, day),
        "day_off": not doctor.works_on(day),
        "prev_day": day - timedelta(days=1) if day > today else None,
        "next_day": day + timedelta(days=1) if day < last_day else None,
    }
    return render(request, "clinic/schedule.html", context)


def book(request, doctor_id):
    doctor = get_object_or_404(Doctor, pk=doctor_id, is_active=True)

    if request.method == "POST":
        form = BookingForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            patient = get_or_create_patient(
                name=data["name"], phone=data["phone"], email=data["email"]
            )
            try:
                appointment = book_appointment(
                    doctor=doctor, patient=patient, start=data["start"], reason=data["reason"]
                )
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                local_start = timezone.localtime(appointment.start)
                messages.success(
                    request,
                    f"Booked {doctor} on {local_start:%A %d %B} at {local_start:%H:%M}. "
                    f"We will call {patient.phone} if anything changes.",
                )
                return redirect(_schedule_url(doctor, local_start.date()))
        chosen = _parse_start(request.POST.get("start"))
    else:
        chosen = _parse_start(request.GET.get("start"))
        day = timezone.localtime(chosen).date() if chosen else timezone.localdate()
        if chosen is None or chosen not in available_slots(doctor, day):
            messages.error(request, "That slot is not available. Please pick another.")
            return redirect(_schedule_url(doctor, day))
        form = BookingForm(initial={"start": timezone.localtime(chosen).strftime("%Y-%m-%dT%H:%M")})

    context = {"doctor": doctor, "form": form, "chosen": chosen}
    return render(request, "clinic/book.html", context)


@staff_member_required
def appointment_list(request):
    status = request.GET.get("status", Appointment.BOOKED)
    valid_statuses = {value for value, _label in Appointment.STATUS_CHOICES}
    appointments = Appointment.objects.select_related("doctor", "patient")
    if status in valid_statuses:
        appointments = appointments.filter(status=status)
    else:
        status = ""  # "all"
    doctor_id = request.GET.get("doctor", "")
    if doctor_id.isdigit():
        appointments = appointments.filter(doctor_id=int(doctor_id))
    context = {
        "appointments": appointments,
        "doctors": Doctor.objects.all(),
        "status_choices": Appointment.STATUS_CHOICES,
        "selected_status": status,
        "selected_doctor": doctor_id,
        "now": timezone.now(),
    }
    return render(request, "clinic/appointment_list.html", context)


@staff_member_required
@require_POST
def cancel_appointment(request, pk):
    appointment = get_object_or_404(Appointment, pk=pk)
    try:
        appointment.cancel()
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"Cancelled: {appointment}.")
    return redirect("clinic:appointment_list")
