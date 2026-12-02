from django.contrib.auth.models import User
from django.db import models

from . import timezones


class UserProfile(models.Model):
    THEME_CHOICES = [
        ("light", "Light"),
        ("dark", "Dark"),
        ("auto", "System Default"),
    ]
    LANGUAGE_CHOICES = [
        ("en", "English"),
        ("hi", "Hindi"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")

    # Personal info
    phone = models.CharField(max_length=20, blank=True)
    department = models.CharField(max_length=100, blank=True)
    designation = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=100, blank=True)
    bio = models.TextField(max_length=500, blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)

    # Preferences
    theme = models.CharField(max_length=10, choices=THEME_CHOICES, default="light")
    language = models.CharField(max_length=10, choices=LANGUAGE_CHOICES, default="en")
    # "auto": the device's own zone (main/timezones.py); any other is a fixed choice, from the whole tz database.
    timezone = models.CharField(max_length=50, choices=timezones.choices, default=timezones.AUTO)

    # Notifications
    notif_email = models.BooleanField(default=True)
    notif_browser = models.BooleanField(default=True)
    notif_shipment = models.BooleanField(default=True)
    notif_orders = models.BooleanField(default=True)
    notif_inventory = models.BooleanField(default=False)

    # Security
    two_factor_enabled = models.BooleanField(default=False)
    # Set when VendorLink provisions a vendor account, so the vendor is asked to
    # replace the generated password on first sign-in. Read and cleared by
    # VendorLink's own views and globally by ForcePasswordChangeMiddleware.
    force_password_change = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} Profile"

    def get_avatar_initials(self):
        name = self.user.get_full_name()
        if name:
            parts = name.split()
            if len(parts) >= 2:
                return f"{parts[0][0]}{parts[-1][0]}".upper()
            return name[0].upper()
        return self.user.username[0].upper()


class Notification(models.Model):
    """One entry in the navbar bell, for one person, from one app.

    Every app writes here through ``main.notifications.notify`` rather than
    keeping a bell of its own, so the bell shows everything a person needs to
    act on across NexGen in one list. ``app`` is the Django app label that
    raised it: the bell labels the entry with it, and hides entries from apps
    the person can no longer open (see ``main.notifications.visible_apps``).
    """

    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="nexgen_notifications")
    app = models.CharField(max_length=40, db_index=True)
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True)
    # Site-relative link to the thing the notification is about; blank = no link.
    url = models.CharField(max_length=500, blank=True)
    # Lets a daily reminder say the same thing once, not once a day. Blank = always new.
    dedupe_key = models.CharField(max_length=120, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read"], name="main_notif_unread_idx"),
            models.Index(fields=["recipient", "app", "dedupe_key"], name="main_notif_dedupe_idx"),
        ]

    def __str__(self):
        return f"[{self.app}] → {self.recipient.username}: {self.title}"
