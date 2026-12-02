"""'Remove' on the Material Rework Users screen strips MR roles; it never deletes the account.

It used to delete the user outright, so an MR admin could give any NexGen
account an MR role and then delete it.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse


def _user(username, *groups, **flags):
    user = User.objects.create_user(username, f"{username}@merillife.com", "pw", **flags)
    for name in groups:
        user.groups.add(Group.objects.get_or_create(name=name)[0])
    return user


class RemoveStripsRolesTests(TestCase):
    def setUp(self):
        self.admin = _user("mradmin", "Material Rework Admin")
        self.client.force_login(self.admin)
        self.url = reverse("material_rework:md_users")

    def _remove(self, target):
        return self.client.post(self.url, {"action": "delete_user", "user_id": target.pk},
                                HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def test_roles_go_and_the_account_stays(self):
        target = _user("wh", "MR Warehouse", "MR PPIC")
        response = self._remove(target)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body["roles_removed"])
        self.assertFalse(body["account_deleted"])
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertFalse(target.groups.exists())

    def test_access_to_other_modules_is_kept(self):
        target = _user("shared", "MR Warehouse", "Recon-Admin", "VendorLink User")
        self._remove(target)
        self.assertEqual(set(target.groups.values_list("name", flat=True)),
                         {"Recon-Admin", "VendorLink User"})

    def test_a_superuser_given_an_mr_role_is_never_deleted(self):
        target = _user("platform", "Material Rework User", is_superuser=True, is_staff=True)
        self._remove(target)
        target.refresh_from_db()
        self.assertTrue(target.is_superuser and target.is_active)
        self.assertFalse(target.groups.filter(name="Material Rework User").exists())

    def test_an_admin_cannot_remove_their_own_roles(self):
        response = self._remove(self.admin)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.admin.groups.filter(name="Material Rework Admin").exists())

    def test_an_unknown_user_is_a_404(self):
        response = self.client.post(self.url, {"action": "delete_user", "user_id": 999999},
                                    HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(User.objects.count(), 1)

    def test_people_without_mr_admin_cannot_remove_anyone(self):
        target = _user("wh", "MR Warehouse")
        self.client.force_login(_user("plainmr", "Material Rework User"))
        self._remove(target)
        self.assertTrue(target.groups.filter(name="MR Warehouse").exists())
