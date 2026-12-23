from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import BaseModel


class Grade(BaseModel):
    """A student's CA + Exam score for one course offering, moving
    through a strict review pipeline: a lecturer enters and submits it,
    only the HOD can approve/reject a submitted grade, and only the Exam
    Officer can publish an approved grade. Editable only while
    Draft/Rejected - "grades become read-only after submission".
    """

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        SUBMITTED = 'submitted', 'Submitted'
        APPROVED = 'approved', 'Approved by HOD'
        REJECTED = 'rejected', 'Rejected by HOD'
        PUBLISHED = 'published', 'Published'

    course_offering = models.ForeignKey(
        'courses.CourseOffering',
        on_delete=models.CASCADE,
        related_name='grades',
    )
    student = models.ForeignKey(
        'students.Student',
        on_delete=models.CASCADE,
        related_name='grades',
    )
    ca1_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(0), MaxValueValidator(20)],
        help_text='First continuous assessment, out of 20.',
    )
    ca2_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(0), MaxValueValidator(20)],
        help_text='Second continuous assessment, out of 20.',
    )
    exam_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(0), MaxValueValidator(60)],
        help_text='Examination score, out of 60.',
    )
    lecturer_comment = models.CharField(
        'comment', max_length=255, blank=True,
        help_text="Lecturer's optional remark about this student on the score sheet.",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        'accounts.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    review_comment = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Grade'
        verbose_name_plural = 'Grades'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['course_offering', 'student'], name='unique_grade_per_student_offering'),
        ]

    def __str__(self):
        return f'{self.student.matric_number} - {self.course_offering}'

    @property
    def ca_score(self):
        """Combined CA1 + CA2, out of 40 - kept as a read-only property so
        anything computing off the total (grade_band, broadsheets, admin
        list_display) doesn't need to know about the CA1/CA2 split.
        """
        return self.ca1_score + self.ca2_score

    @property
    def total_score(self):
        return self.ca_score + self.exam_score

    @property
    def grade_band(self):
        """Most-specific-wins lookup: a band scoped to the student's own
        programme beats one scoped to their department, which beats the
        college-wide default (department AND programme both blank) - see
        GradeBand's docstring. Fetched as one query (bands in this score
        range are typically a handful even with several departments/
        programmes each defining their own scale) and resolved in Python
        rather than three separate queries.

        Cached on the instance - letter_grade and grade_point both read
        this, and callers like the Master Broadsheet resolve both per
        grade, so without caching a single row triggers this query twice.
        """
        if getattr(self, '_grade_band_cache', 'unset') != 'unset':
            return self._grade_band_cache

        from .grade_band import GradeBand

        total = self.total_score
        student = self.student
        programme_band = department_band = default_band = None
        for band in GradeBand.objects.filter(min_score__lte=total, max_score__gte=total):
            if student.programme_id and band.programme_id == student.programme_id:
                programme_band = programme_band or band
            elif band.programme_id is None and band.department_id == student.department_id:
                department_band = department_band or band
            elif band.programme_id is None and band.department_id is None:
                default_band = default_band or band
        self._grade_band_cache = programme_band or department_band or default_band
        return self._grade_band_cache

    @property
    def letter_grade(self):
        band = self.grade_band
        return band.letter if band else None

    @property
    def grade_point(self):
        band = self.grade_band
        return band.grade_point if band else None

    @property
    def is_editable(self):
        return self.status in (self.Status.DRAFT, self.Status.REJECTED)
