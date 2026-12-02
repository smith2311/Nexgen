from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from real_estate import roles


class Command(BaseCommand):
    help = 'Create the Django groups for Real Estate Management RBAC'

    def handle(self, *args, **options):
        for name in roles.ALL_GROUPS:
            _, created = Group.objects.get_or_create(name=name)
            self.stdout.write('  {}: {}'.format(
                'Created' if created else 'Already exists', name))
        self.stdout.write(self.style.SUCCESS('Real Estate roles ready.'))
