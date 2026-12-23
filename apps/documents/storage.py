"""
Where e-book files live. They must not be reachable by URL, or the
download restriction would mean nothing, so new uploads are written to
PRIVATE_MEDIA_ROOT, which no web server should map. Files uploaded before
this are still read from MEDIA_ROOT until ``manage.py secure_documents``
moves them; the stored file names in the database are the same either way.
"""
import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils._os import safe_join


class PrivateDocumentStorage(FileSystemStorage):

    # Read from settings on every use (the parent class caches these).
    @property
    def base_location(self):
        return str(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def path(self, name):
        private = safe_join(self.location, name)
        legacy = safe_join(str(settings.MEDIA_ROOT), name)
        if not os.path.exists(private) and os.path.exists(legacy):
            return legacy
        return private

    def url(self, name):
        return ''  # there is deliberately no direct link to these files


def document_storage():
    return PrivateDocumentStorage()
