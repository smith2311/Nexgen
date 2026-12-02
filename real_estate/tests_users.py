"""Real Estate User Master and the RE-Admin role it hands out."""
import json

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from . import roles


def _user(name, group=None, **kw):
    user = get_user_model().objects.create_user(
        username=name, email='{}@merillife.com'.format(name),
        password='x', **kw)
    if group:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


class RoleTests(TestCase):
    def test_admin_holds_every_capability(self):
        admin = _user('admin', roles.GROUP_ADMIN)
        self.assertTrue(all(roles.capabilities_for(admin).values()))

    def test_superuser_is_admin_and_others_have_no_role(self):
        self.assertEqual(roles.role_for(_user('boss', is_superuser=True)),
                         roles.ROLE_ADMIN)
        self.assertIsNone(roles.role_for(_user('nobody')))

    def test_only_admin_manages_users(self):
        for group in (roles.GROUP_MANAGER, roles.GROUP_VIEWER):
            self.assertFalse(roles.can(_user(group, group), 'manage_users'))

    def test_role_is_one_query_then_cached(self):
        admin = _user('admin', roles.GROUP_ADMIN)
        with self.assertNumQueries(1):
            roles.role_for(admin)
            roles.can(admin, 'delete')
            roles.capabilities_for(admin)


class UserMasterApiTests(TestCase):
    def setUp(self):
        self.admin = _user('admin', roles.GROUP_ADMIN)
        self.other = _user('other')
        self.client.force_login(self.admin)

    def _send(self, method, url, body=None):
        return getattr(self.client, method)(
            url, json.dumps(body or {}), content_type='application/json')

    def _groups(self, user):
        return set(user.groups.values_list('name', flat=True))

    def test_add_then_remove(self):
        res = self._send('post', reverse('real_estate:user_assign'),
                         {'user_id': self.other.pk})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['data']['role'], roles.ROLE_ADMIN)
        self.assertEqual(self._groups(self.other), {roles.GROUP_ADMIN})

        res = self._send('delete', reverse('real_estate:user_remove',
                                           args=[self.other.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._groups(self.other), set())
        self.assertEqual(LogEntry.objects.filter(
            object_id=str(self.other.pk)).count(), 2)

    def test_promote_replaces_old_role_and_keeps_other_groups(self):
        viewer = _user('viewer', roles.GROUP_VIEWER)
        viewer.groups.add(Group.objects.create(name='Unrelated'))
        self._send('post', reverse('real_estate:user_assign'),
                   {'user_id': viewer.pk})
        self.assertEqual(self._groups(viewer),
                         {roles.GROUP_ADMIN, 'Unrelated'})

    def test_only_admin_role_is_assignable(self):
        res = self._send('post', reverse('real_estate:user_assign'),
                         {'user_id': self.other.pk, 'role': 'viewer'})
        self.assertEqual(res.status_code, 400)

    def test_cannot_change_self_or_a_superuser(self):
        boss = _user('boss', is_superuser=True)
        for pk in (self.admin.pk, boss.pk):
            res = self._send('delete', reverse('real_estate:user_remove',
                                               args=[pk]))
            self.assertEqual(res.status_code, 400)
        self.assertEqual(self._groups(self.admin), {roles.GROUP_ADMIN})

    def test_inactive_user_cannot_be_added(self):
        ghost = _user('ghost', is_active=False)
        res = self._send('post', reverse('real_estate:user_assign'),
                         {'user_id': ghost.pk})
        self.assertEqual(res.status_code, 400)

    def _list_queries(self):
        with CaptureQueriesContext(connection) as ctx:
            data = self.client.get(reverse('real_estate:user_list')).json()
        return len(ctx), data

    def test_list_query_count_does_not_grow_with_members(self):
        few, _ = self._list_queries()
        _user('boss', is_superuser=True)
        for i in range(5):
            _user('v{}'.format(i), roles.GROUP_VIEWER)
        many, data = self._list_queries()
        self.assertEqual(few, many)
        self.assertEqual(data['stats'], {'total': 7, 'admin': 2})
        self.assertNotIn('other', [d['username'] for d in data['data']])

    def test_search_finds_active_users(self):
        data = self.client.get(reverse('real_estate:user_search'),
                               {'q': 'oth'}).json()
        self.assertEqual([d['username'] for d in data['data']], ['other'])


class UserMasterAccessTests(TestCase):
    def test_non_admins_are_refused(self):
        for group in (roles.GROUP_MANAGER, roles.GROUP_VIEWER, None):
            self.client.force_login(_user(group or 'none', group))
            res = self.client.get(reverse('real_estate:user_list'))
            self.assertEqual(res.status_code, 403)
            self.assertEqual(
                self.client.get(reverse('real_estate:user_master')).status_code,
                302)

    def test_admin_page_loads_and_shows_the_tab(self):
        self.client.force_login(_user('admin', roles.GROUP_ADMIN))
        html = self.client.get(reverse('real_estate:user_master')).content.decode()
        self.assertIn('components/user_master/user_master.js', html)
        self.assertIn('js/real_estate/re_user_master.js', html)

    def test_tab_hidden_from_viewer(self):
        self.client.force_login(_user('viewer', roles.GROUP_VIEWER))
        html = self.client.get(reverse('real_estate:master')).content.decode()
        self.assertNotIn(reverse('real_estate:user_master'), html)


class LandingTileTests(TestCase):
    """The platform dashboard offers the Real Estate tile to every RE role only."""

    def _tile_names(self, user):
        self.client.force_login(user)
        apps = self.client.get(reverse('landing_page')).context['applications']
        return [app['name'] for app in apps]

    def test_every_re_role_sees_the_tile(self):
        for group in roles.ALL_GROUPS:
            self.assertIn('Real Estate', self._tile_names(_user(group, group)))

    def test_user_without_a_role_does_not(self):
        self.assertNotIn('Real Estate', self._tile_names(_user('nobody')))

    def test_home_shows_user_master_card_to_admin_only(self):
        url = reverse('real_estate:user_master')
        self.client.force_login(_user('admin', roles.GROUP_ADMIN))
        self.assertIn(url, self.client.get(reverse('real_estate:home')).content.decode())
        self.client.force_login(_user('viewer', roles.GROUP_VIEWER))
        self.assertNotIn(url, self.client.get(reverse('real_estate:home')).content.decode())
