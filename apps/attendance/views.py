import csv
import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.generic import TemplateView, View

from apps.core.constants import Role
from apps.core.mixins import RoleRequiredMixin
from apps.core.utils.helpers import csv_safe
from apps.courses.models import CourseOffering
from apps.courses.selectors import get_class_group, get_class_list_for_offerings, get_lecturer_class_groups

from . import selectors, services
from .models import AttendanceRecord

PERIODS = (1, 2, 3, 4)


class AttendanceRoleMixin(RoleRequiredMixin):
    """Lecturers (and HODs who teach) - only ever for their own courses."""
    allowed_roles = (Role.LECTURER, Role.HOD)

    def get_group(self, pk):
        lecturer = getattr(self.request.user, 'lecturer_profile', None)
        offering = get_object_or_404(
            CourseOffering.objects.select_related('course', 'semester', 'semester__session'),
            pk=pk, lecturer=lecturer, lecturer__isnull=False,
        )
        return offering, get_class_group(offering)


class AttendanceClassListView(AttendanceRoleMixin, TemplateView):
    template_name = 'attendance/class_list.html'

    def get_context_data(self, **kwargs):
        from apps.academics.selectors import get_current_semesters

        context = super().get_context_data(**kwargs)
        lecturer = getattr(self.request.user, 'lecturer_profile', None)
        show_all = self.request.GET.get('all') == '1'
        semesters = None if show_all else get_current_semesters()
        context['groups'] = get_lecturer_class_groups(lecturer, semesters=semesters) if lecturer else []
        context['show_all'] = show_all
        return context


def _parse_meeting(data):
    """(date, period) from the request, defaulting to today's first class."""
    try:
        date = datetime.date.fromisoformat(data.get('date', ''))
    except ValueError:
        date = timezone.localdate()
    period = data.get('period', '1')
    return date, int(period) if period in {str(p) for p in PERIODS} else 1


class MarkAttendanceView(AttendanceRoleMixin, TemplateView):
    template_name = 'attendance/mark.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        offering, group = self.get_group(kwargs['pk'])
        date, period = _parse_meeting(self.request.GET)
        marks = selectors.get_marks(group, date=date, period=period)
        rows = [
            {'student': reg.student, 'status': marks.get(reg.student_id, AttendanceRecord.Status.PRESENT)}
            for reg in get_class_list_for_offerings(group)
        ]
        context.update({
            'offering': offering, 'rows': rows, 'date': date, 'period': period, 'periods': PERIODS,
            'today': timezone.localdate(), 'already_marked': bool(marks),
            'statuses': AttendanceRecord.Status.choices,
        })
        return context

    def post(self, request, pk):
        offering, group = self.get_group(pk)
        date, period = _parse_meeting(request.POST)
        statuses = {
            key.removeprefix('status-'): value
            for key, value in request.POST.items() if key.startswith('status-')
        }
        try:
            saved = services.save_attendance(
                group, date=date, period=period, statuses=statuses, marked_by=request.user,
            )
        except ValidationError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(
                request, f'Attendance saved for {saved} student(s) on {date:%d %b %Y} (class {period}).',
            )
        url = reverse('attendance:mark', args=[offering.pk])
        return redirect(f"{url}?{urlencode({'date': date.isoformat(), 'period': period})}")


class AttendanceReportView(AttendanceRoleMixin, TemplateView):
    template_name = 'attendance/report.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        offering, group = self.get_group(kwargs['pk'])
        rows, meetings = selectors.get_attendance_summary(group, get_class_list_for_offerings(group))
        context.update({'offering': offering, 'rows': rows, 'meetings': meetings})
        return context


class AttendanceExportView(AttendanceRoleMixin, View):
    def get(self, request, pk):
        offering, group = self.get_group(pk)
        rows, _ = selectors.get_attendance_summary(group, get_class_list_for_offerings(group))
        filename = f'attendance-{offering.course.code}-{offering.semester.session.name}.csv'.replace('/', '-')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        writer = csv.writer(response)
        writer.writerow(['Matric Number', 'Name', 'Present', 'Late', 'Absent', 'Excused', 'Attendance %'])
        for row in rows:
            writer.writerow([
                csv_safe(row['student'].matric_number), csv_safe(row['student'].user.get_full_name()),
                row['present'], row['late'], row['absent'], row['excused'],
                '' if row['percentage'] is None else row['percentage'],
            ])
        return response
