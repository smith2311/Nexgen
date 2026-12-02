"""
Payment Tracker — Users screen scope tests
─────────────────────────────────────────────────────────────────────────────
A Payment Tracker Admin manages the module's own roster and nothing more:

  1. Role, revoke and deactivate act only on someone the screen lists. Any
     other user id is a 404, because the id comes from the form.
  2. A platform administrator is never changed from here.
  3. Deactivating is platform-wide, so it is refused for an account that has
     access outside Payment Tracker — including one an admin has just added
     by email to get it onto the list.

These guards were lost once in a merge (1004bbe2), so they are pinned here.
"""
from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse

from main.utils import PLATFORM_ADMIN_PERMS

from .access import PAYMENT_TRACKER_ADMIN, PAYMENT_TRACKER_USER


class UsersScreenScopeTests(TestCase):
    def setUp(self):
        self.admin_group, _ = Group.objects.get_or_create(name=PAYMENT_TRACKER_ADMIN)
        self.user_group, _ = Group.objects.get_or_create(name=PAYMENT_TRACKER_USER)
        self.other_group, _ = Group.objects.get_or_create(name="Billing-Admin")

        self.admin = User.objects.create_user("pt.admin", "pt.admin@merillife.com")
        self.admin.groups.add(self.admin_group)
        self.client.force_login(self.admin)

        # Someone who exists only for Payment Tracker.
        self.member = User.objects.create_user("pt.only", "pt.only@merillife.com")
        self.member.groups.add(self.user_group)
        # A Payment Tracker member who also works in another module.
        self.shared = User.objects.create_user("pt.billing", "pt.billing@merillife.com")
        self.shared.groups.add(self.user_group, self.other_group)
        # Not on the roster at all.
        self.outsider = User.objects.create_user("outsider", "outsider@merillife.com")
        self.outsider.groups.add(self.other_group)
        self.superuser = User.objects.create_superuser("root", "root@merillife.com", "x")

    def _post(self, name, user, **data):
        return self.client.post(reverse(f"payment_tracker:{name}", args=[user.pk]), data)

    def _role_names(self, user):
        return set(user.groups.values_list("name", flat=True))

    # 1. Only the listed members ─────────────────────────────────────────────
    def test_actions_on_a_non_member_are_404(self):
        self.assertEqual(self._post("users_set_role", self.outsider, role=PAYMENT_TRACKER_ADMIN).status_code, 404)
        self.assertEqual(self._post("users_revoke", self.outsider).status_code, 404)
        self.assertEqual(self._post("users_deactivate", self.outsider).status_code, 404)
        self.outsider.refresh_from_db()
        self.assertTrue(self.outsider.is_active)
        self.assertEqual(self._role_names(self.outsider), {"Billing-Admin"})

    def test_a_superuser_off_the_roster_cannot_be_deactivated_or_promoted(self):
        self.assertEqual(self._post("users_deactivate", self.superuser).status_code, 404)
        self.assertEqual(self._post("users_set_role", self.superuser, role=PAYMENT_TRACKER_USER).status_code, 404)
        self.superuser.refresh_from_db()
        self.assertTrue(self.superuser.is_active)

    def test_members_can_still_be_managed(self):
        self._post("users_set_role", self.member, role=PAYMENT_TRACKER_ADMIN)
        self.assertEqual(self._role_names(self.member), {PAYMENT_TRACKER_ADMIN})
        self._post("users_revoke", self.shared)
        self.assertEqual(self._role_names(self.shared), {"Billing-Admin"})

    # 2. Platform administrators ─────────────────────────────────────────────
    def test_a_platform_admin_on_the_roster_is_left_alone(self):
        self.superuser.groups.add(self.user_group)
        staff_admin = User.objects.create_user("staff.admin", "staff.admin@merillife.com", is_staff=True)
        for perm in PLATFORM_ADMIN_PERMS:
            app_label, codename = perm.split(".")
            staff_admin.user_permissions.add(Permission.objects.get(content_type__app_label=app_label,
                                                                    codename=codename))
        staff_admin.groups.add(self.user_group)
        for target in (self.superuser, staff_admin):
            self.assertEqual(self._post("users_deactivate", target).status_code, 403)
            self.assertEqual(self._post("users_revoke", target).status_code, 403)
            self.assertEqual(self._post("users_set_role", target, role=PAYMENT_TRACKER_ADMIN).status_code, 403)
            target.refresh_from_db()
            self.assertTrue(target.is_active)
            self.assertEqual(self._role_names(target), {PAYMENT_TRACKER_USER})

    # 3. Deactivating ────────────────────────────────────────────────────────
    def test_deactivates_an_account_that_only_has_payment_tracker(self):
        self._post("users_deactivate", self.member)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)

    def test_refuses_to_deactivate_an_account_with_other_access(self):
        self._post("users_deactivate", self.shared)
        self.shared.refresh_from_db()
        self.assertTrue(self.shared.is_active)

        staff = User.objects.create_user("staff", "staff@merillife.com", is_staff=True)
        staff.groups.add(self.user_group)
        self._post("users_deactivate", staff)
        staff.refresh_from_db()
        self.assertTrue(staff.is_active)

    def test_adding_someone_by_email_does_not_open_the_way_to_deactivating_them(self):
        self.client.post(reverse("payment_tracker:users_add"),
                         {"email": self.outsider.email, "role": PAYMENT_TRACKER_USER})
        self.assertEqual(self._role_names(self.outsider), {"Billing-Admin", PAYMENT_TRACKER_USER})
        self._post("users_deactivate", self.outsider)
        self.outsider.refresh_from_db()
        self.assertTrue(self.outsider.is_active)

    def test_page_offers_deactivate_only_where_it_is_allowed(self):
        self.superuser.groups.add(self.user_group)
        page = self.client.get(reverse("payment_tracker:users")).content.decode()
        self.assertIn(reverse("payment_tracker:users_deactivate", args=[self.member.pk]), page)
        self.assertNotIn(reverse("payment_tracker:users_deactivate", args=[self.shared.pk]), page)
        self.assertIn(reverse("payment_tracker:users_revoke", args=[self.shared.pk]), page)
        self.assertNotIn(reverse("payment_tracker:users_deactivate", args=[self.superuser.pk]), page)
        self.assertNotIn(reverse("payment_tracker:users_revoke", args=[self.superuser.pk]), page)
