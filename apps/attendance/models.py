from django.db import models

from apps.core.models import TimeStampedModel, UUIDModel


class AttendanceSession(UUIDModel, TimeStampedModel):
    """One class meeting of one course offering. The offering carries the
    course, semester and academic session.
    """

    course_offering = models.ForeignKey(
        'courses.CourseOffering', on_delete=models.CASCADE, related_name='attendance_sessions',
    )
    date = models.DateField()
    period = models.PositiveSmallIntegerField(
        default=1, help_text='1 for the first class of the day, 2 for a second one, and so on.',
    )
    marked_by = models.ForeignKey('accounts.User', null=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        verbose_name = 'Attendance Session'
        verbose_name_plural = 'Attendance Sessions'
        ordering = ['-date', '-period']
        constraints = [
            models.UniqueConstraint(
                fields=['course_offering', 'date', 'period'], name='unique_attendance_session_per_class',
            ),
        ]

    def __str__(self):
        return f'{self.course_offering} - {self.date} (class {self.period})'


class AttendanceRecord(UUIDModel, TimeStampedModel):
    class Status(models.TextChoices):
        PRESENT = 'present', 'Present'
        ABSENT = 'absent', 'Absent'
        LATE = 'late', 'Late'
        EXCUSED = 'excused', 'Excused'

    session = models.ForeignKey(AttendanceSession, on_delete=models.CASCADE, related_name='records')
    student = models.ForeignKey(
        'students.Student', on_delete=models.CASCADE, related_name='attendance_records',
    )
    status = models.CharField(max_length=10, choices=Status.choices)

    class Meta:
        verbose_name = 'Attendance Record'
        verbose_name_plural = 'Attendance Records'
        constraints = [
            models.UniqueConstraint(fields=['session', 'student'], name='unique_attendance_per_student_session'),
        ]

    def __str__(self):
        return f'{self.student.matric_number} - {self.get_status_display()}'
