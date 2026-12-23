# Django Clinic Booking

A small appointment-booking app for a clinic, built with Django. Patients pick a doctor, see which time slots are free on a given day and book one. Staff manage doctors, patients and appointments in the Django admin or on a staff-only appointments page.

The interesting part is the booking rules: the app never lets a doctor be double-booked, never lets a booking land outside working hours or in the past, and keeps those rules in one place so the public form, the admin and the code all behave the same way.

> Portfolio project. All sample doctors and patients are invented. It is not a medical records system; see [Limitations](#limitations) before using it for anything real.

## The problem

A clinic with paper diaries or chat messages ends up with double bookings, appointments at odd hours and no quick way to see who is free when. This project models the part that matters most: **turning a doctor's working hours into slots and making sure each slot is held by at most one person.**

## Features

- Doctors with their own working hours, appointment length (10 to 120 minutes) and an on/off switch.
- Day view of a doctor's schedule: free slots are links, taken slots are struck out, past slots are greyed. Patient names are never shown on the public page.
- Public booking form (name, phone, optional email and reason). Patients are identified by phone number and reused on later bookings.
- Staff-only appointments page with status and doctor filters and a Cancel button. Staff sign in through the admin login.
- Django admin for doctors, patients and appointments, with "cancel" and "mark completed" actions.
- `seed_demo_clinic` command that loads invented demo data (safe to run twice).
- 51 automated tests.

## Booking rules

Every rule is enforced in `Appointment.clean()` (`clinic/models.py`), so nothing can skip them by going through a different door.

| Rule | What happens if it is broken |
| --- | --- |
| The start time must be in the future | Rejected with "must be booked for a future time" |
| The start time must be within the booking window (90 days by default) | Rejected |
| The doctor must be active | Rejected |
| The doctor must work that weekday (weekend is Friday and Saturday by default) | Rejected |
| The appointment must fit inside the doctor's working hours | Rejected |
| The start must sit on the doctor's slot grid (for example 09:00, 09:30, ... for 30-minute slots) | Rejected |
| No overlap with another booked appointment of the same doctor | Rejected as "already booked" |
| No overlap with another booked appointment of the same patient (even with a different doctor) | Rejected |
| Cancelled appointments free their slot immediately | Slot can be booked again |
| Only future, booked appointments can be cancelled | Rejected otherwise |

Back-to-back appointments (10:00 to 10:30, then 10:30 to 11:00) are allowed. As a second line of defence, the database itself has a partial unique constraint on (doctor, start) for booked appointments, so even two simultaneous requests cannot both get the same slot.

## Setup

Requires Python 3.10 or newer.

```bash
git clone https://github.com/Asm-Rumman/django-clinic-booking.git
cd django-clinic-booking

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python manage.py migrate
python manage.py seed_demo_clinic       # optional: invented demo data
python manage.py createsuperuser        # needed for the staff pages and admin
python manage.py runserver
```

Open http://127.0.0.1:8000/.

## Usage

| URL | Who | What |
| --- | --- | --- |
| `/` | Anyone | List of active doctors |
| `/doctors/<id>/?date=YYYY-MM-DD` | Anyone | One doctor's slots for a day |
| `/doctors/<id>/book/?start=YYYY-MM-DDTHH:MM` | Anyone | Booking form for a free slot |
| `/appointments/` | Staff | All appointments, with filters and Cancel |
| `/admin/` | Staff | Manage doctors, patients and appointments |

Try it: open the home page, pick a doctor, click a green slot, fill in the form, then sign in as the superuser and look at `/appointments/`.

Settings you may want to change (`clinic_project/settings.py`):

- `TIME_ZONE` is `Asia/Dhaka`.
- `CLINIC_WEEKEND_DAYS` is `(4, 5)`, meaning Friday and Saturday (Monday is 0).
- `CLINIC_BOOKING_WINDOW_DAYS` is `90`, how far ahead a new appointment may be booked.
- `DJANGO_SECRET_KEY`, `DJANGO_DEBUG` and `DJANGO_ALLOWED_HOSTS` are read from the environment. The built-in key is a development placeholder only.

## Running the tests

```bash
python manage.py test
```

The tests cover model validation, slot generation, every booking rule above (including the database constraint), the public and staff views, the admin, extreme or malformed dates in URLs and forms, and the seed command. Service-level tests pin the clock, so they pass on any day.

## Project layout

```
django-clinic-booking/
├── manage.py
├── requirements.txt
├── clinic_project/            # settings and root URLs
└── clinic/
    ├── models.py              # Doctor, Patient, Appointment + all booking rules
    ├── scheduling.py          # slot generation and book_appointment() service
    ├── forms.py               # public booking form
    ├── views.py               # public pages and staff pages
    ├── urls.py
    ├── admin.py               # admin setup and actions
    ├── migrations/
    ├── management/commands/
    │   └── seed_demo_clinic.py
    ├── templates/clinic/      # base, doctor list, schedule, booking, appointment list
    └── tests.py
```

## Design notes

- **One home for the rules.** Views and the admin never re-implement checks; they call `full_clean()` or `book_appointment()`.
- **Duration is copied onto each appointment**, so changing a doctor's slot length later does not move existing bookings.
- **Aware datetimes everywhere** (`USE_TZ = True`); slots are built in the current time zone.
- **The clock can be injected** (`now=` and `reference_time`), which keeps the tests deterministic.

## Limitations

- **Not for real patient data.** There is no audit log, encryption beyond Django's defaults, or privacy review. Use invented data only.
- Patients are identified by phone number alone, with no verification. Two people sharing a phone number are treated as one patient, and the first name entered is kept.
- Patients cannot cancel or reschedule themselves; only staff can cancel.
- No reminders (email or SMS), no waiting list, no recurring appointments, no doctor leave or holiday calendar.
- Every doctor has one working-hours window per day; lunch breaks are not modelled.
- SQLite is used for simplicity. On a busy production database, add a stronger locking strategy; the partial unique constraint already prevents duplicate slots.
