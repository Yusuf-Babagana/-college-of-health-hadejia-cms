import os

from django.db import models

from apps.core.models import TimeStampedModel, UUIDModel
from apps.core.utils.validators import validate_pdf_file

from .storage import document_storage


def document_upload_path(instance, filename):
    return f'documents/{instance.department_id}/{filename}'


class Document(UUIDModel, TimeStampedModel):
    """A PDF a department shares - lecture notes, timetables, circulars -
    with its students, its lecturers, or both."""

    class Audience(models.TextChoices):
        STUDENTS = 'students', 'Department students'
        LECTURERS = 'lecturers', 'Department lecturers'
        BOTH = 'both', 'Students and lecturers'

    department = models.ForeignKey(
        'departments.Department', on_delete=models.CASCADE, related_name='documents',
    )
    title = models.CharField(max_length=150)
    description = models.CharField(max_length=255, blank=True)
    # Optional: lets students registered for the course open it, whatever
    # their department (General Studies e-books).
    course = models.ForeignKey(
        'courses.Course', null=True, blank=True, on_delete=models.SET_NULL, related_name='documents',
    )
    file = models.FileField(
        upload_to=document_upload_path, validators=[validate_pdf_file], storage=document_storage,
    )
    audience = models.CharField(max_length=10, choices=Audience.choices, default=Audience.STUDENTS)
    uploaded_by = models.ForeignKey(
        'accounts.User', null=True, on_delete=models.SET_NULL, related_name='uploaded_documents',
    )

    class Meta:
        verbose_name = 'E-Book'
        verbose_name_plural = 'E-Books'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} ({self.department.code})'

    @property
    def filename(self):
        return os.path.basename(self.file.name)

    @property
    def file_type(self):
        return os.path.splitext(self.file.name)[1].lstrip('.').upper() or 'FILE'

    def delete(self, *args, **kwargs):
        stored = self.file
        super().delete(*args, **kwargs)
        if stored:
            stored.delete(save=False)
