from django.core.exceptions import ValidationError
from django.db import models

from apps.core.constants import Level, SemesterName
from apps.core.models import BaseModel


class CalendarActivity(BaseModel):
    """One dated activity on a session's academic calendar. Programme,
    department, level and semester each narrow who it applies to; left
    blank they mean "everyone".
    """

    session = models.ForeignKey(
        'academics.AcademicSession', on_delete=models.PROTECT, related_name='calendar_activities',
    )
    semester_name = models.CharField(
        'semester', max_length=10, choices=SemesterName.choices, blank=True,
        help_text='Leave blank for an activity that is not tied to one semester.',
    )
    programme = models.ForeignKey(
        'admissions.Programme', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    department = models.ForeignKey(
        'departments.Department', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    level = models.PositiveSmallIntegerField(choices=Level.choices, null=True, blank=True)
    title = models.CharField('academic activity', max_length=150)
    start_date = models.DateField()
    end_date = models.DateField(help_text='Same as the start date for a one-day activity.')
    description = models.TextField('description / additional information', blank=True)
    created_by = models.ForeignKey(
        'accounts.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', editable=False,
    )

    class Meta:
        verbose_name = 'Calendar Activity'
        verbose_name_plural = 'Calendar Activities'
        ordering = ['start_date', 'title']

    def __str__(self):
        return f'{self.title} ({self.start_date} - {self.end_date})'

    def clean(self):
        if self.title:
            self.title = ' '.join(self.title.split())
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({'end_date': 'The activity cannot end before it starts.'})
        if self.programme_id and self.level and self.level not in self.programme.levels:
            raise ValidationError({'level': f'{self.programme} does not have a {self.get_level_display()}.'})
        if not (self.session_id and self.title and self.start_date and self.end_date):
            return
        # The same activity, for the same audience, on overlapping dates is a
        # duplicate. Different activities may overlap (a holiday inside the
        # lecture period).
        clash = CalendarActivity.objects.filter(
            session_id=self.session_id, semester_name=self.semester_name, programme_id=self.programme_id,
            department_id=self.department_id, level=self.level, title__iexact=self.title,
            start_date__lte=self.end_date, end_date__gte=self.start_date,
        ).exclude(pk=self.pk).first()
        if clash:
            raise ValidationError(
                f'"{clash.title}" is already on this calendar from {clash.start_date:%d %b %Y} '
                f'to {clash.end_date:%d %b %Y}.'
            )

    @property
    def is_single_day(self):
        return self.start_date == self.end_date
