from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, TemplateView, UpdateView, View

from apps.core.constants import Role
from apps.core.mixins import PaginatedListMixin, RoleRequiredMixin
from apps.core.utils.helpers import csv_safe
from apps.courses.models import CourseOffering
from apps.courses.selectors import get_class_group, get_class_list_for_offerings, get_lecturer_classes

from . import selectors, services
from .forms import GradeBandForm, GradeEntryFormSet
from .models import Grade, GradeBand


# ---------------------------------------------------------------------------
# Grade bands (Exam Officer configures the grading scale)
# ---------------------------------------------------------------------------

class GradeBandRoleMixin(RoleRequiredMixin):
    allowed_roles = (Role.EXAM_OFFICER, Role.SUPER_ADMIN)


class GradeBandListView(GradeBandRoleMixin, ListView):
    template_name = 'results/grade_band_list.html'
    context_object_name = 'grade_bands'

    def get_queryset(self):
        return selectors.get_grade_bands()


class GradeBandCreateView(GradeBandRoleMixin, CreateView):
    model = GradeBand
    form_class = GradeBandForm
    template_name = 'results/grade_band_form.html'
    success_url = reverse_lazy('results:grade_band_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Grade Band'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Grade band "{form.instance}" created.')
        return super().form_valid(form)


class GradeBandUpdateView(GradeBandRoleMixin, UpdateView):
    model = GradeBand
    form_class = GradeBandForm
    template_name = 'results/grade_band_form.html'
    success_url = reverse_lazy('results:grade_band_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object}'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Grade band "{form.instance}" updated.')
        return super().form_valid(form)


class GradeBandDeleteView(GradeBandRoleMixin, View):
    def post(self, request, pk):
        band = get_object_or_404(GradeBand, pk=pk)
        band.delete(hard=True)  # reference data - a mistaken band should just go away, no archive/restore needed
        messages.success(request, 'Grade band removed.')
        return redirect('results:grade_band_list')


# ---------------------------------------------------------------------------
# Lecturer: grade entry + submit
# ---------------------------------------------------------------------------

class LecturerResultsRoleMixin(RoleRequiredMixin):
    """Anyone with a Lecturer profile handles grading for their own
    assigned offerings - including an HOD, who keeps their Lecturer
    profile after promotion (see apps.lecturers.models.Lecturer.clean())
    and is often still assigned courses to teach directly.
    """
    allowed_roles = (Role.LECTURER, Role.HOD)


class LecturerOfferingListView(LecturerResultsRoleMixin, ListView):
    """FR-LEC-01: defaults to THE current active semester's workload;
    a semester filter lets the lecturer reach past offerings too, so a
    semester going inactive mid-grading never strands unsubmitted work.
    """
    template_name = 'results/lecturer_offering_list.html'
    context_object_name = 'offerings'

    def get_queryset(self):
        lecturer_profile = getattr(self.request.user, 'lecturer_profile', None)
        self.current_semester_filter = 'all'
        if not lecturer_profile:
            return CourseOffering.objects.none()

        # No single global "active semester" exists anymore (levels run
        # different semesters), so the unfiltered default is all semesters.
        semester_param = self.request.GET.get('semester')
        semester = None if semester_param in (None, '', 'all') else semester_param
        self.current_semester_filter = semester_param or 'all'

        return get_lecturer_classes(lecturer_profile, semesters=[semester] if semester else None)

    def get_context_data(self, **kwargs):
        from apps.academics.models import Semester

        context = super().get_context_data(**kwargs)
        context['semesters'] = Semester.objects.select_related('session', 'programme')
        context['current_semester_filter'] = self.current_semester_filter
        return context


def _get_class(request, pk):
    """(offering, registrations) for one of this lecturer's classes. A shared
    course lists everyone registered across its programme semesters."""
    lecturer_profile = getattr(request.user, 'lecturer_profile', None)
    offering = get_object_or_404(
        CourseOffering.objects.select_related('course', 'course__department', 'semester', 'semester__session'),
        pk=pk, lecturer=lecturer_profile, lecturer__isnull=False,
    )
    return offering, get_class_list_for_offerings(get_class_group(offering))


def _filter_class(registrations, data):
    """Search and filter a class list. Returns (filters, registrations)."""
    filters = {key: data.get(key, '').strip() for key in ('q', 'programme', 'department', 'level')}
    words = filters['q'].lower().split()

    def matches(reg):
        student = reg.student
        haystack = f'{student.matric_number} {student.user.get_full_name()}'.lower()
        return (
            all(word in haystack for word in words)
            and filters['programme'] in ('', str(student.programme_id))
            and filters['department'] in ('', str(student.department_id))
            and filters['level'] in ('', str(student.level))
        )

    return filters, [reg for reg in registrations if matches(reg)]


class ClassListView(LecturerResultsRoleMixin, TemplateView):
    template_name = 'results/class_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        offering, registrations = _get_class(self.request, kwargs['pk'])
        filters, shown = _filter_class(registrations, self.request.GET)
        students = [reg.student for reg in registrations]

        def options(pairs):
            return sorted({(str(value), label) for value, label in pairs if value}, key=lambda o: o[1])

        context.update({
            'offering': offering,
            'registrations': shown,
            'total_count': len(registrations),
            'filters': filters,
            'programme_options': options((s.programme_id, s.programme.name if s.programme else '') for s in students),
            'department_options': options((s.department_id, s.department.name) for s in students),
            'level_options': options((s.level, s.get_level_display()) for s in students),
        })
        return context


class ClassListExportView(LecturerResultsRoleMixin, View):
    """FR-LEC-02: export the class roster as CSV."""

    def get(self, request, pk):
        import csv

        from django.http import HttpResponse

        offering, registrations = _get_class(request, pk)
        _, registrations = _filter_class(registrations, request.GET)

        filename = f'class-list-{offering.course.code}-{offering.semester}.csv'.replace('/', '-').replace(' ', '-')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow(['Matric Number', 'Name', 'Level', 'Email', 'Phone', 'Programme', 'Department'])
        for reg in registrations:
            writer.writerow([
                reg.student.matric_number,
                reg.student.user.get_full_name(),
                reg.student.get_level_display(),
                reg.student.user.email,
                reg.student.user.phone_number,
                reg.student.programme.name if reg.student.programme else '',
                reg.student.department.name,
            ])
        return response


class GradeEntryView(LecturerResultsRoleMixin, View):
    template_name = 'results/grade_entry.html'

    def get_offering(self, request, pk):
        lecturer_profile = getattr(request.user, 'lecturer_profile', None)
        return get_object_or_404(CourseOffering, pk=pk, lecturer=lecturer_profile, lecturer__isnull=False)

    def get_formset(self, offering, data=None):
        editable_qs = selectors.get_grades_for_offerings(get_class_group(offering)).filter(
            status__in=[Grade.Status.DRAFT, Grade.Status.REJECTED],
        ).order_by('student__matric_number')
        return GradeEntryFormSet(data, queryset=editable_qs, prefix='grades')

    def _locked_grades(self, offering):
        return selectors.get_grades_for_offerings(get_class_group(offering)).exclude(
            status__in=[Grade.Status.DRAFT, Grade.Status.REJECTED],
        ).order_by('student__matric_number')

    def get(self, request, pk):
        offering = self.get_offering(request, pk)
        services.sync_grades_for_offering(offering)
        formset = self.get_formset(offering)
        return render(request, self.template_name, self._context(offering, formset))

    def _context(self, offering, formset):
        return {
            'offering': offering, 'formset': formset, 'locked_grades': self._locked_grades(offering),
            'rejection': next(filter(None, map(selectors.get_latest_rejection, get_class_group(offering))), None),
        }

    def post(self, request, pk):
        offering = self.get_offering(request, pk)
        formset = self.get_formset(offering, data=request.POST)
        if formset.is_valid():
            formset.save()
            messages.success(request, 'Grades saved.')
            return redirect('results:grade_entry', pk=offering.pk)

        messages.error(request, 'Please correct the errors below.')
        return render(request, self.template_name, self._context(offering, formset))


class SubmitGradesView(LecturerResultsRoleMixin, View):
    def post(self, request, pk):
        lecturer_profile = getattr(request.user, 'lecturer_profile', None)
        offering = get_object_or_404(CourseOffering, pk=pk, lecturer=lecturer_profile, lecturer__isnull=False)
        count = services.submit_grades(offering)
        if count:
            messages.success(request, f'Submitted {count} grade(s) for HOD review.')
        else:
            messages.warning(request, 'No editable grades to submit.')
        return redirect('results:grade_entry', pk=offering.pk)


# ---------------------------------------------------------------------------
# HOD: review submitted grades
# ---------------------------------------------------------------------------

class HODReviewRoleMixin(RoleRequiredMixin):
    """Super Admin gets cross-department oversight of the review queue,
    since their account isn't tied to a single Lecturer profile.
    """
    allowed_roles = (Role.HOD, Role.SUPER_ADMIN)

    def get_department(self):
        lecturer_profile = getattr(self.request.user, 'lecturer_profile', None)
        return lecturer_profile.department if lecturer_profile else None

    def is_overseer(self):
        # Super Admins and Django superusers (the admin account) see every department.
        return self.request.user.is_super_admin

    def get_offering_or_404(self, pk):
        """An offering this reviewer may act on: the HOD's own department's,
        or any for an overseer."""
        offerings = CourseOffering.all_objects.select_related(
            'course', 'course__department', 'course__programme', 'semester', 'semester__session',
            'semester__programme', 'lecturer', 'lecturer__user',
        )
        department = self.get_department()
        if department:
            return get_object_or_404(offerings, pk=pk, course__department=department)
        if self.is_overseer():
            return get_object_or_404(offerings, pk=pk)
        raise Http404


class GradeReviewListView(HODReviewRoleMixin, PaginatedListMixin, ListView):
    """Pending score sheets - one row per course submission."""
    template_name = 'results/grade_review_list.html'
    context_object_name = 'sheets'

    def get_queryset(self):
        department = self.get_department()
        if not department and not self.is_overseer():
            return []

        filter_department = department or self.request.GET.get('department')
        return selectors.get_pending_score_sheets(filter_department)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        department = self.get_department()
        context['department'] = department
        context['is_overseer'] = self.is_overseer()
        if self.is_overseer():
            from apps.departments.selectors import get_active_departments

            context['departments'] = get_active_departments()
            context['current_department'] = self.request.GET.get('department', '')
        return context


class ScoreSheetDetailView(HODReviewRoleMixin, TemplateView):
    """The complete score sheet, inspected before approving or rejecting."""
    template_name = 'results/score_sheet_review.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        offering = self.get_offering_or_404(kwargs['pk'])
        grades = list(selectors.get_grades_for_offering(offering).order_by('student__matric_number'))
        pending = [g for g in grades if g.status == Grade.Status.SUBMITTED]
        context.update({
            'offering': offering,
            'programme': offering.course.programme or offering.semester.programme,
            'grades': grades,
            'pending_count': len(pending),
            'submitted_at': max((g.submitted_at for g in pending if g.submitted_at), default=None),
            'token': services.score_sheet_token(pending),
            'reviews': offering.score_sheet_reviews.select_related('reviewed_by'),
        })
        return context


class ReviewScoreSheetView(HODReviewRoleMixin, View):
    approve = True

    def post(self, request, pk):
        offering = self.get_offering_or_404(pk)
        try:
            review = services.review_score_sheet(
                offering, approve=self.approve, reviewer=request.user,
                reason=request.POST.get('reason', ''), expected_token=request.POST.get('token', ''),
            )
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect('results:score_sheet_review', pk=offering.pk)

        if self.approve:
            messages.success(request, f'Approved the {offering.course.code} score sheet ({review.student_count} students).')
        else:
            messages.success(
                request,
                f'Rejected the {offering.course.code} score sheet. It has been returned to the lecturer.',
            )
        return redirect('results:grade_review_list')


# ---------------------------------------------------------------------------
# Exam Officer: compile + publish
# ---------------------------------------------------------------------------

class ExamOfficerRoleMixin(RoleRequiredMixin):
    allowed_roles = (Role.EXAM_OFFICER, Role.SUPER_ADMIN)


class GradeCollationListView(ExamOfficerRoleMixin, PaginatedListMixin, ListView):
    """FR-EXM-01: cross-department visibility into every locked grade
    (submitted, approved, rejected, or published) across all semesters
    by default - not just the ones ready to publish.
    """
    template_name = 'results/grade_collation_list.html'
    context_object_name = 'grades'

    def get_queryset(self):
        # No single global "active semester" exists anymore (levels run
        # different semesters), so the unfiltered default is all semesters.
        semester_param = self.request.GET.get('semester')
        semester = None if semester_param in (None, '', 'all') else semester_param
        self.current_semester_filter = semester_param or 'all'

        return selectors.get_collated_grades(
            department=self.request.GET.get('department'),
            semester=semester,
            status=self.request.GET.get('status'),
        )

    def get_context_data(self, **kwargs):
        from apps.academics.models import Semester
        from apps.departments.selectors import get_active_departments

        context = super().get_context_data(**kwargs)
        context['departments'] = get_active_departments()
        context['semesters'] = Semester.objects.select_related('session', 'programme')
        context['current_department'] = self.request.GET.get('department', '')
        context['current_semester'] = self.current_semester_filter
        context['current_status'] = self.request.GET.get('status', '')
        context['status_choices'] = Grade.Status.choices
        return context


class UnlockGradeView(ExamOfficerRoleMixin, View):
    """FR-EXM-04: reopen any locked grade for lecturer correction."""
    def post(self, request, pk):
        grade = get_object_or_404(Grade, pk=pk)
        comment = request.POST.get('comment', '').strip()
        try:
            services.unlock_grade(grade, comment=comment)
        except ValidationError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, f'Unlocked {grade} - the lecturer can now correct and resubmit it.')
        return redirect('results:grade_collation_list')


class ApprovedGradeListView(ExamOfficerRoleMixin, PaginatedListMixin, ListView):
    """FR: Compile Results - HOD-approved grades awaiting publication."""
    template_name = 'results/approved_grade_list.html'
    context_object_name = 'grades'

    def get_queryset(self):
        return selectors.get_approved_grades(
            department=self.request.GET.get('department'),
            semester=self.request.GET.get('semester'),
        )

    def get_context_data(self, **kwargs):
        from apps.academics.models import Semester
        from apps.departments.selectors import get_active_departments

        context = super().get_context_data(**kwargs)
        context['departments'] = get_active_departments()
        context['semesters'] = Semester.objects.select_related('session', 'programme')
        context['current_department'] = self.request.GET.get('department', '')
        context['current_semester'] = self.request.GET.get('semester', '')

        offering_ids = set(self.get_queryset().values_list('course_offering_id', flat=True))
        context['offerings'] = CourseOffering.objects.filter(pk__in=offering_ids).select_related('course', 'semester')
        return context


class PublishGradesBulkView(ExamOfficerRoleMixin, View):
    """FR-EXM: Select/Mark-all - publish every HOD-approved grade across
    however many course offerings were checked on the Compile Results
    page, in one action (one still works fine with just one checked).
    """
    def post(self, request):
        offering_ids = request.POST.getlist('offering_ids')
        offerings = list(CourseOffering.objects.filter(pk__in=offering_ids))
        if not offerings:
            messages.warning(request, 'No course offerings were selected.')
            return redirect('results:approved_grade_list')

        count = services.publish_grades_for_offerings(offerings)
        if count:
            messages.success(
                request, f'Published {count} result(s) across {len(offerings)} course offering(s).',
            )
        else:
            messages.warning(request, 'No approved grades to publish for the selected course offering(s).')
        return redirect('results:approved_grade_list')


# ---------------------------------------------------------------------------
# Student: view results
# ---------------------------------------------------------------------------

class MyResultsView(RoleRequiredMixin, TemplateView):
    allowed_roles = (Role.STUDENT,)
    template_name = 'results/my_results.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student_profile = getattr(self.request.user, 'student_profile', None)
        context['student_profile'] = student_profile
        if not student_profile:
            return context

        context.update(selectors.get_transcript_for_student(student_profile))
        return context


class MyScoreSheetView(RoleRequiredMixin, TemplateView):
    """FR: a student's live CA1/CA2 scores for every course they're
    registered for, visible the moment a lecturer saves them - unlike
    "My Results", this doesn't wait for submission/approval/publish.
    """
    allowed_roles = (Role.STUDENT,)
    template_name = 'results/my_score_sheet.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student_profile = getattr(self.request.user, 'student_profile', None)
        context['student_profile'] = student_profile
        if student_profile:
            context['score_rows'] = selectors.get_score_sheet_for_student(student_profile)
        return context


# ---------------------------------------------------------------------------
# Transcript (Exam Office only)
# ---------------------------------------------------------------------------

class MyTranscriptPDFView(RoleRequiredMixin, View):
    """Students no longer generate transcripts: they are issued by the Exam
    Office only. The URL stays so old links get a clear refusal."""
    allowed_roles = (Role.STUDENT,)

    def get(self, request):
        raise PermissionDenied('Transcripts are issued by the Examination Office.')


class TranscriptSearchView(ExamOfficerRoleMixin, TemplateView):
    template_name = 'results/transcript_search.html'

    def get_context_data(self, **kwargs):
        from apps.students.selectors import get_student_list

        context = super().get_context_data(**kwargs)
        query = self.request.GET.get('q', '').strip()
        context['search_query'] = query
        context['students'] = get_student_list(search=query) if query else None
        return context


class StudentTranscriptPDFView(ExamOfficerRoleMixin, View):
    def get(self, request, pk):
        from apps.core.utils.pdf import render_to_pdf_response
        from apps.students.models import Student

        student = get_object_or_404(Student, pk=pk)
        transcript = selectors.get_transcript_for_student(student)
        return render_to_pdf_response(
            'results/transcript_pdf.html',
            {
                'student': student,
                'college_name': 'College of Health Sciences and Technology, Hadejia',
                **transcript,
            },
            filename=f'transcript-{student.matric_number}.pdf'.replace('/', '-'),
        )


# ---------------------------------------------------------------------------
# Broadsheet (Exam Officer, per course offering)
# ---------------------------------------------------------------------------

class BroadsheetPDFView(ExamOfficerRoleMixin, View):
    def get(self, request, pk):
        from apps.core.utils.pdf import render_to_pdf_response

        offering = get_object_or_404(CourseOffering, pk=pk)
        grades = list(selectors.get_broadsheet_for_offering(offering))
        pass_count = sum(1 for g in grades if g.letter_grade != 'F')

        return render_to_pdf_response(
            'results/broadsheet_pdf.html',
            {
                'offering': offering,
                'grades': grades,
                'total_count': len(grades),
                'pass_count': pass_count,
                'fail_count': len(grades) - pass_count,
                'college_name': 'College of Health Sciences and Technology, Hadejia',
            },
            filename=f'broadsheet-{offering.course.code}-{offering.semester}.pdf'.replace('/', '-').replace(' ', '-'),
        )


class BroadsheetCSVExportView(ExamOfficerRoleMixin, View):
    """FR-EXM-06: the same per-course broadsheet as CSV/Excel."""

    def get(self, request, pk):
        import csv

        from django.http import HttpResponse

        offering = get_object_or_404(CourseOffering, pk=pk)
        grades = selectors.get_broadsheet_for_offering(offering)

        filename = f'broadsheet-{offering.course.code}-{offering.semester}.csv'.replace('/', '-').replace(' ', '-')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow(['Matric Number', 'Name', 'CA', 'Exam', 'Total', 'Grade', 'Points', 'Comment'])
        for grade in grades:
            writer.writerow([
                grade.student.matric_number,
                grade.student.user.get_full_name(),
                grade.ca_score,
                grade.exam_score,
                grade.total_score,
                grade.letter_grade or '',
                grade.grade_point if grade.grade_point is not None else '',
                csv_safe(grade.lecturer_comment),
            ])
        return response


class MasterBroadsheetView(ExamOfficerRoleMixin, TemplateView):
    """FR-EXM-06: the pivoted master broadsheet for one programme+level
    +semester, ready for the Academic Board - viewable here, exportable
    as CSV below.

    Scoped by Programme, not Department: a department (e.g. Community
    Health) can run several programmes with different curricula (CHEW,
    JCHEW, ...), so the level dropdown is narrowed to whatever levels the
    selected programme actually runs (Programme.levels) once one is
    chosen - a 2-level Certificate programme never offers a 300 Level
    option.
    """
    template_name = 'results/master_broadsheet.html'

    def get_context_data(self, **kwargs):
        from apps.academics.models import Semester
        from apps.admissions.models import Programme
        from apps.core.constants import Level

        context = super().get_context_data(**kwargs)
        context['programmes'] = Programme.objects.filter(is_active=True).select_related('department').order_by('name')
        context['semesters'] = Semester.objects.select_related('session', 'programme')
        context['current_programme'] = self.request.GET.get('programme', '')
        context['current_semester'] = self.request.GET.get('semester', '')
        context['current_level'] = self.request.GET.get('level', '')

        programme_id = self.request.GET.get('programme')
        semester_id = self.request.GET.get('semester')
        level = self.request.GET.get('level')

        selected_programme = None
        if programme_id:
            selected_programme = get_object_or_404(Programme, pk=programme_id)
            context['selected_programme'] = selected_programme
            level_labels = dict(Level.choices)
            context['level_choices'] = [(lv, level_labels[lv]) for lv in selected_programme.levels]
        else:
            context['level_choices'] = Level.choices

        if selected_programme and semester_id and level:
            semester = get_object_or_404(Semester, pk=semester_id)
            context['broadsheet'] = selectors.get_master_broadsheet(
                programme=selected_programme, semester=semester, level=level,
            )
            context['selected_semester'] = semester
            context['selected_level'] = int(level)

        return context


class MasterBroadsheetExportView(ExamOfficerRoleMixin, View):
    """FR-EXM-06: the same pivot, as a downloadable CSV for the board."""

    def get(self, request):
        import csv

        from django.http import HttpResponse

        from apps.academics.models import Semester
        from apps.admissions.models import Programme

        programme = get_object_or_404(Programme, pk=request.GET.get('programme'))
        semester = get_object_or_404(Semester, pk=request.GET.get('semester'))
        level = request.GET.get('level')

        broadsheet = selectors.get_master_broadsheet(programme=programme, semester=semester, level=level)

        filename = f'broadsheet-{programme.short_code}-{level}L-{semester}.csv'.replace('/', '-').replace(' ', '-')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow(
            ['S/N', 'Matric Number', 'Name'] + [course.code for course in broadsheet['courses']]
            + ['GPA', 'Remark'],
        )
        for serial, row in enumerate(broadsheet['rows'], start=1):
            writer.writerow(
                [serial, row['student'].matric_number, row['student'].user.get_full_name()]
                + [(grade.total_score if grade else '') for grade in row['grades']]
                + [row['gpa'] if row['gpa'] is not None else '', row['remark']],
            )
        return response
