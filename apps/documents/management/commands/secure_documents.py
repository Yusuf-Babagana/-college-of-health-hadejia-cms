import filecmp
import os
import shutil

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.documents.models import Document


class Command(BaseCommand):
    help = (
        'Move e-book files uploaded before private storage out of MEDIA_ROOT, so they can no longer '
        'be fetched by URL. Dry run unless --apply is given. Database rows are not changed.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Actually move the files.')

    def handle(self, *args, apply=False, **options):
        moved = missing = secure = 0
        for name in Document.objects.values_list('file', flat=True):
            source = os.path.join(settings.MEDIA_ROOT, name)
            target = os.path.join(settings.PRIVATE_MEDIA_ROOT, name)
            if not os.path.exists(source):
                if os.path.exists(target):
                    secure += 1
                else:
                    missing += 1
                    self.stderr.write(f'Missing file: {name}')
                continue
            self.stdout.write(f'{"Moving" if apply else "Would move"}: {name}')
            if apply:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if not os.path.exists(target):
                    shutil.copy2(source, target)
                # Never remove the original unless the copy is identical.
                if not filecmp.cmp(source, target, shallow=False):
                    self.stderr.write(f'Copy differs, original kept: {name}')
                    continue
                os.remove(source)
            moved += 1
        summary = f'{moved} to move' if not apply else f'{moved} moved'
        self.stdout.write(self.style.SUCCESS(f'{summary}, {secure} already private, {missing} missing.'))
