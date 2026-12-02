"""The Material Rework Users screen has a Remove button.

The Remove action (``delete_user``, see tests_remove_roles.py) existed on the
server but nothing on the screen called it, so an admin could not take anyone
out of Material Rework without clearing every role by hand. The button is shown
to Material Rework admins, never on their own row, and never to anyone else.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse


def _user(username, *groups, **flags):
    user = User.objects.create_user(username, f"{username}@merillife.com", "pw", **flags)
    for name in groups:
        user.groups.add(Group.objects.get_or_create(name=name)[0])
    return user


class RemoveButtonTests(TestCase):

    def setUp(self):
        self.admin = _user("mradmin", "Material Rework Admin")
        self.worker = _user("wh", "MR Warehouse")
        self.url = reverse("material_rework:md_users")

    def _page(self, user):
        self.client.force_login(user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_an_admin_gets_a_remove_button_on_other_peoples_rows(self):
        page = self._page(self.admin)
        self.assertIn(f"removeMdUser({self.worker.pk},", page)
        self.assertIn("btn-remove-user", page)

    def test_an_admin_has_no_remove_button_on_their_own_row(self):
        self.assertNotIn(f"removeMdUser({self.admin.pk},", self._page(self.admin))

    def test_someone_without_mr_admin_cannot_even_open_the_screen(self):
        self.client.force_login(_user("wh2", "MR Warehouse"))
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("removeMdUser(", response.content.decode())
