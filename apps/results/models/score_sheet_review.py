from django.db import models

from apps.core.models import TimeStampedModel, UUIDModel


class ScoreSheetReview(UUIDModel, TimeStampedModel):
    """History of the HOD's decision on one submitted score sheet (every
    submitted grade of a course offering, approved or rejected together).
    Grade rows carry only their latest review, so this is what keeps each
    decision - who, when, and why - after a resubmission.
    """

    class Decision(models.TextChoices):
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    course_offering = models.ForeignKey(
        'courses.CourseOffering', on_delete=models.CASCADE, related_name='score_sheet_reviews',
    )
    decision = models.CharField(max_length=10, choices=Decision.choices)
    reviewed_by = models.ForeignKey(
        'accounts.User', null=True, on_delete=models.SET_NULL, related_name='+',
    )
    reason = models.CharField(max_length=255, blank=True)
    student_count = models.PositiveIntegerField()
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Score Sheet Review'
        verbose_name_plural = 'Score Sheet Reviews'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.course_offering} - {self.get_decision_display()}'
