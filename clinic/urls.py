"""URLs for the clinic app."""
from django.urls import path

from . import views

app_name = "clinic"

urlpatterns = [
    path("", views.doctor_list, name="doctor_list"),
    path("doctors/<int:doctor_id>/", views.schedule, name="schedule"),
    path("doctors/<int:doctor_id>/book/", views.book, name="book"),
    path("appointments/", views.appointment_list, name="appointment_list"),
    path("appointments/<int:pk>/cancel/", views.cancel_appointment, name="cancel_appointment"),
]
