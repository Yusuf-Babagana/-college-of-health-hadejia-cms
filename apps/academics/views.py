from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, FormView, ListView, TemplateView, UpdateView, View

from apps.core.constants import Level, Role
from apps.core.mixins import PaginatedListMixin, RoleRequiredMixin

from . import selectors, services
from .forms import (
    AcademicSessionForm,
    CalendarActivityForm,
    LevelSemesterSelectionForm,
    LevelSemesterStateForm,
    RegistrationWindowForm,
    SemesterForm,
)
from .models import AcademicSession, CalendarActivity, LevelSemesterState, Semester


class AcademicCalendarView(LoginRequiredMixin, TemplateView):
    """The academic calendar with a live countdown - a student sees their
    own level's semester and the activities for their programme, staff see
    every semester currently running and can filter any session."""
    template_name = 'academics/calendar.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = getattr(self.request.user, 'student_profile', None)
        if student:
            semester = selectors.get_semester_for_level(student.level, student.programme_id)
            semesters = [semester] if semester else []
        else:
            semesters = list(selectors.get_current_semesters())
        context['semesters'] = semesters
        context['events'] = selectors.get_calendar_events(semesters)
        context['countdown'] = selectors.get_semester_countdown(semesters)

        if student:
            session = semesters[0].session if semesters else None
            activities = list(selectors.get_calendar_activities(
                session, programme=student.programme_id, department=student.department_id,
                level=student.level, audience_only=True,
            )) if session else []
        else:
            session, activities = self._staff_activities(context)

        user = self.request.user
        context.update({
            'student': student,
            'session': session,
            'activities': activities,
            'view_mode': 'calendar' if self.request.GET.get('view') == 'calendar' else 'list',
            'can_manage': user.is_superuser or user.role in AcademicManagementRoleMixin.allowed_roles,
        })
        if context['view_mode'] == 'calendar':
            context['months'] = selectors.build_month_grid(activities)
        return context

    def _staff_activities(self, context):
        from apps.departments.selectors import get_active_departments

        data = self.request.GET
        sessions = selectors.get_active_sessions()
        departments = get_active_departments()
        programmes = selectors.get_active_programmes()
        session = _pick(sessions, data.get('session')) or selectors.get_current_session() or sessions.first()
        programme = _pick(programmes, data.get('programme'))
        department = _pick(departments, data.get('department'))
        level = data.get('level', '')
        level = int(level) if level.isdigit() else None
        context.update({
            'sessions': sessions, 'programmes': programmes, 'departments': departments,
            'level_choices': Level.choices, 'current_programme': programme,
            'current_department': department, 'current_level': level,
        })
        if not session:
            return None, []
        return session, list(selectors.get_calendar_activities(
            session, programme=programme, department=department, level=level,
        ))


def _pick(queryset, raw):
    """The row of ``queryset`` with pk ``raw``, or None if blank or bogus."""
    return queryset.filter(pk=raw).first() if raw and _is_uuid(raw) else None


class AcademicManagementRoleMixin(RoleRequiredMixin):
    """FR-REG-01/02/03: session/semester management is the Registrar's
    job, not ICT Admin's - so this deliberately does NOT include
    Role.ICT_ADMIN, unlike the department/course/lecturer mixins.
    """
    allowed_roles = (Role.REGISTRAR, Role.SUPER_ADMIN)


class SessionListView(AcademicManagementRoleMixin, PaginatedListMixin, ListView):
    template_name = 'academics/session_list.html'
    context_object_name = 'sessions'

    def get_queryset(self):
        return selectors.get_session_list(
            search=self.request.GET.get('q'),
            include_archived=self.request.GET.get('archived') == '1',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search_query'] = self.request.GET.get('q', '')
        context['show_archived'] = self.request.GET.get('archived') == '1'
        return context


class SessionCreateView(AcademicManagementRoleMixin, CreateView):
    model = AcademicSession
    form_class = AcademicSessionForm
    template_name = 'academics/session_form.html'
    success_url = reverse_lazy('academics:session_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Academic Session'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Academic session "{form.instance.name}" created.')
        return super().form_valid(form)


class SessionUpdateView(AcademicManagementRoleMixin, UpdateView):
    model = AcademicSession
    form_class = AcademicSessionForm
    template_name = 'academics/session_form.html'
    success_url = reverse_lazy('academics:session_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object.name}'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Academic session "{form.instance.name}" updated.')
        return super().form_valid(form)


class SessionArchiveToggleView(AcademicManagementRoleMixin, View):
    def post(self, request, pk):
        session = get_object_or_404(AcademicSession.all_objects, pk=pk)
        if session.is_deleted:
            services.restore_session(session)
            messages.success(request, f'Session "{session.name}" restored.')
        else:
            services.archive_session(session)
            messages.success(request, f'Session "{session.name}" archived.')
        return redirect('academics:session_list')


class SemesterListView(AcademicManagementRoleMixin, PaginatedListMixin, ListView):
    template_name = 'academics/semester_list.html'
    context_object_name = 'semesters'

    def get_queryset(self):
        return selectors.get_semester_list(
            session=self.request.GET.get('session'),
            include_archived=self.request.GET.get('archived') == '1',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['sessions'] = selectors.get_active_sessions()
        context['current_session'] = self.request.GET.get('session', '')
        context['show_archived'] = self.request.GET.get('archived') == '1'
        return context


class SemesterCreateView(AcademicManagementRoleMixin, CreateView):
    model = Semester
    form_class = SemesterForm
    template_name = 'academics/semester_form.html'
    success_url = reverse_lazy('academics:semester_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Semester'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Semester "{form.instance}" created.')
        return super().form_valid(form)


class SemesterUpdateView(AcademicManagementRoleMixin, UpdateView):
    model = Semester
    form_class = SemesterForm
    template_name = 'academics/semester_form.html'
    success_url = reverse_lazy('academics:semester_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object}'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Semester "{form.instance}" updated.')
        return super().form_valid(form)


class SemesterArchiveToggleView(AcademicManagementRoleMixin, View):
    def post(self, request, pk):
        semester = get_object_or_404(Semester.all_objects, pk=pk)
        if semester.is_deleted:
            services.restore_semester(semester)
            messages.success(request, f'Semester "{semester}" restored.')
        else:
            services.archive_semester(semester)
            messages.success(request, f'Semester "{semester}" archived.')
        return redirect('academics:semester_list')


class LevelSemesterStateView(AcademicManagementRoleMixin, FormView):
    """FR-REG-02, per level: each student level runs its own current
    semester (Level 100 can be in First Semester while Level 200 is in
    Second), so the Registrar sets every level's semester here instead
    of activating one semester globally.
    """
    form_class = LevelSemesterStateForm
    template_name = 'academics/level_states.html'
    success_url = reverse_lazy('academics:level_states')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        current_ids = {state.pk for state in selectors.get_level_semester_states()}
        history = list(selectors.get_level_state_history())
        for state in history:
            state.is_current = state.pk in current_ids
        # The table's per-level rows are the college-wide defaults (no
        # programme) and show the current one; every programme-specific
        # row (current and past) is listed separately.
        states_by_level = {
            state.level: state for state in history if state.programme_id is None and state.is_current
        }
        context['programme_states'] = [state for state in history if state.programme_id]
        context['level_rows'] = [
            {'level': value, 'label': label, 'state': states_by_level.get(value)}
            for value, label in Level.choices
        ]
        context['semesters'] = Semester.objects.select_related('session', 'programme')
        context['programmes'] = selectors.get_active_programmes()
        context['selection_form'] = kwargs.get('selection_form') or LevelSemesterSelectionForm()
        return context

    def post(self, request, *args, **kwargs):
        removing = request.POST.get('remove_programme_state')
        if removing:
            state = (
                LevelSemesterState.objects.filter(pk=removing, programme__isnull=False)
                .select_related('programme', 'semester').first()
                if _is_uuid(removing) else None
            )
            if state:
                label = f'{state.programme} / {state.get_level_display()} / {state.semester}'
                state.delete()
                messages.success(request, f'Removed {label}.')
            return redirect(self.success_url)
        # The Program -> Level -> Semester-Session selector posts a
        # "programme" field; the per-row table forms don't.
        if 'programme' in request.POST:
            form = LevelSemesterSelectionForm(request.POST)
            if form.is_valid():
                level = form.cleaned_data['level']
                semester = form.cleaned_data['semester']
                programme = form.cleaned_data['programme']
                try:
                    services.set_level_semester(level, semester, programme=programme)
                except ValidationError as exc:
                    messages.error(request, ' '.join(exc.messages))
                    return redirect(self.success_url)
                _report_set(request, f'{dict(Level.choices)[level]} ({programme})', semester,
                            selectors.get_semester_for_level(level, programme))
                return redirect(self.success_url)
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(self.success_url)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        level = form.cleaned_data['level']
        semester = form.cleaned_data['semester']
        level_label = dict(form.fields['level'].choices)[level]
        if semester:
            try:
                services.set_level_semester(level, semester)
            except ValidationError as exc:
                messages.error(self.request, ' '.join(exc.messages))
                return redirect(self.success_url)
            _report_set(self.request, level_label, semester, selectors.get_semester_for_level(level))
        else:
            removed = services.clear_level_semester(level)
            remaining = selectors.get_semester_for_level(level)
            if not removed:
                messages.info(self.request, f'{level_label} had no semester in progress.')
            elif remaining:
                messages.success(self.request, f'Removed {removed.semester}; {level_label} is now in {remaining}.')
            else:
                messages.success(self.request, f'{level_label} now has no semester in progress.')
        return redirect(self.success_url)


def _report_set(request, label, semester, current):
    """A level keeps every semester it was given; the latest is current.
    Say so plainly when the one just added is history rather than current."""
    if current == semester:
        messages.success(request, f'{label} is now in {semester}.')
    else:
        messages.warning(
            request,
            f'{semester} was recorded for {label}, but {current} is later and remains the current semester.',
        )


def _is_uuid(raw):
    import uuid
    try:
        uuid.UUID(str(raw))
        return True
    except ValueError:
        return False


def _get_programme(raw_id):
    try:
        return selectors.get_active_programmes().filter(pk=raw_id).first() if raw_id else None
    except (ValueError, ValidationError):
        return None


class ProgrammeSessionOptionsView(AcademicManagementRoleMixin, View):
    """JSON: the academic sessions that apply to a programme, for the
    Semester form's Programme -> Session dropdowns."""

    def get(self, request):
        programme = _get_programme(request.GET.get('programme'))
        sessions = [
            {'value': str(session.pk), 'label': session.name}
            for session in selectors.get_sessions_for_programme(programme)
        ]
        return JsonResponse({'sessions': sessions})


class ProgrammeLevelOptionsView(AcademicManagementRoleMixin, View):
    """JSON: the levels a programme spans, for the cascading selector."""

    def get(self, request):
        programme = _get_programme(request.GET.get('programme'))
        if programme is None:
            return JsonResponse({'levels': []})
        levels = [{'value': v, 'label': label} for v, label in selectors.get_levels_for_programme(programme)]
        return JsonResponse({'levels': levels})


class ProgrammeLevelSemesterOptionsView(AcademicManagementRoleMixin, View):
    """JSON: the Semester-Session combinations for a programme + level.
    Empty when the programme/level pair is invalid."""

    def get(self, request):
        programme = _get_programme(request.GET.get('programme'))
        level = request.GET.get('level', '')
        if programme is None or not level.isdigit() or int(level) not in programme.levels:
            return JsonResponse({'semesters': []})
        semesters = [
            {'value': str(s.pk), 'label': str(s)}
            for s in selectors.get_semesters_for_selection(programme)
        ]
        return JsonResponse({'semesters': semesters})


class SemesterRegistrationWindowView(AcademicManagementRoleMixin, FormView):
    """FR-REG-03: set/modify registration deadlines for a semester. Each
    semester has its own window since different levels can be running
    different semesters at the same time.
    """
    form_class = RegistrationWindowForm
    template_name = 'academics/registration_window.html'
    success_url = reverse_lazy('academics:semester_list')

    def dispatch(self, request, *args, **kwargs):
        self.semester = get_object_or_404(Semester, pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        return {
            'registration_start': self.semester.registration_start,
            'registration_end': self.semester.registration_end,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['semester'] = self.semester
        return context

    def form_valid(self, form):
        services.set_registration_window(
            self.semester,
            start=form.cleaned_data['registration_start'],
            end=form.cleaned_data['registration_end'],
        )
        messages.success(self.request, f'Registration window updated for {self.semester}.')
        return redirect(self.success_url)


class CalendarActivityMixin(AcademicManagementRoleMixin):
    model = CalendarActivity
    form_class = CalendarActivityForm
    template_name = 'academics/calendar_activity_form.html'

    def get_success_url(self):
        return f"{reverse('academics:calendar')}?session={self.object.session_id}"


class CalendarActivityCreateView(CalendarActivityMixin, CreateView):
    def get_initial(self):
        initial = super().get_initial()
        session = _pick(selectors.get_active_sessions(), self.request.GET.get('session'))
        if session:
            initial['session'] = session.pk
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = 'Add Calendar Activity'
        return context

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, f'"{form.instance.title}" added to the calendar.')
        return super().form_valid(form)


class CalendarActivityUpdateView(CalendarActivityMixin, UpdateView):
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form_title'] = f'Edit {self.object.title}'
        return context

    def form_valid(self, form):
        messages.success(self.request, f'"{form.instance.title}" updated.')
        return super().form_valid(form)


class CalendarActivityDeleteView(AcademicManagementRoleMixin, View):
    def post(self, request, pk):
        activity = get_object_or_404(CalendarActivity, pk=pk)
        activity.delete()  # soft delete
        messages.success(request, f'"{activity.title}" removed from the calendar.')
        return redirect(f"{reverse('academics:calendar')}?session={activity.session_id}")
