"""
Read-only queries for academic sessions, semesters, and level states.
"""
from .models import AcademicSession, LevelSemesterState, Semester


def get_session_list(*, search=None, include_archived=False):
    manager = AcademicSession.all_objects if include_archived else AcademicSession.objects
    qs = manager.all()
    if search:
        qs = qs.filter(name__icontains=search)
    return qs


def get_active_sessions():
    """For dropdowns elsewhere (semester form, student admission form)."""
    return AcademicSession.objects.all()


def get_sessions_for_programme(programme):
    """Academic sessions that apply to a programme: those it is attached
    to, plus every session with no programmes listed (those apply to all).
    No programme -> no sessions, which keeps the Session dropdown empty
    until a Programme has been chosen."""
    from django.db.models import Q

    if programme is None:
        return AcademicSession.objects.none()
    programme_id = getattr(programme, 'pk', programme)
    return AcademicSession.objects.filter(
        Q(programmes=programme_id) | Q(programmes__isnull=True),
    ).distinct()


def get_semester_list(*, session=None, include_archived=False):
    manager = Semester.all_objects if include_archived else Semester.objects
    qs = manager.select_related('session', 'programme')
    if session:
        qs = qs.filter(session_id=session)
    return qs


def _recency_key(state):
    """Ordering for "which of a scope's states is current": the newest
    session wins, then the later semester within it (Second over First)."""
    return (state.semester.session.name, state.semester.name)


def _latest(states):
    return max(states, key=_recency_key, default=None)


def get_semester_for_level(level, programme=None):
    """The semester a given student level is currently running, or None
    if the Registrar hasn't opened one for that level. This replaces the
    old single global "active semester" - a student's (or course's)
    current semester is always resolved through their level.

    A level can hold several states over time (one per semester); the
    current one is the latest by session then semester.

    Pass ``programme`` (a Programme or its pk) to honour a
    programme-specific state; with none set - or no programme given -
    the college-wide default (programme NULL) applies.
    """
    states = list(
        LevelSemesterState.objects.filter(level=level).select_related('semester', 'semester__session')
    )
    programme_id = getattr(programme, 'pk', programme)
    if programme_id:
        state = _latest(s for s in states if s.programme_id == programme_id)
        if state:
            return state.semester
    state = _latest(s for s in states if s.programme_id is None)
    return state.semester if state else None


def _current_state_ids():
    """pks of the current state per (programme, level) scope."""
    latest = {}
    for state in LevelSemesterState.objects.select_related('semester', 'semester__session'):
        key = (state.programme_id, state.level)
        if key not in latest or _recency_key(state) > _recency_key(latest[key]):
            latest[key] = state
    return [state.pk for state in latest.values()]


def get_current_semesters_for_level(level):
    """Every distinct semester currently running for a level - the
    college-wide default plus each programme's own - newest session
    first. A level is no longer in one semester: each programme can be in
    its own, so anything that must reach students of every programme
    (a General Studies course) has to cover all of them.
    """
    seen = {}
    for state in LevelSemesterState.objects.filter(
        pk__in=_current_state_ids(), level=level,
    ).select_related('semester', 'semester__session'):
        seen.setdefault(state.semester_id, state.semester)
    return sorted(seen.values(), key=lambda semester: (semester.session.name, semester.name), reverse=True)


def get_level_semester_states():
    """Every level's CURRENT state (one per programme + level scope), for
    the Registrar's level-state screen and staff dashboards. Older
    semesters kept as history are excluded - see get_level_state_history."""
    return LevelSemesterState.objects.filter(pk__in=_current_state_ids()).select_related(
        'semester', 'semester__session', 'programme',
    ).order_by('level', 'programme__name')


def get_level_state_history():
    """Every state row, current and past."""
    return LevelSemesterState.objects.select_related(
        'semester', 'semester__session', 'programme',
    ).order_by('level', 'programme__name', '-semester__session__name', '-semester__name')


def get_active_programmes():
    """Programmes offered in the Program -> Level -> Semester-Session
    selector. Deliberately NOT routed through programme.department,
    which is NULL on every existing row."""
    from apps.admissions.models import Programme

    return Programme.objects.filter(is_active=True).order_by('name')


def get_levels_for_programme(programme):
    """[(value, label)] for the levels a programme spans (100 up to
    duration_levels x 100)."""
    from apps.core.constants import Level

    labels = dict(Level.choices)
    return [(value, labels[value]) for value in programme.levels]


def get_semesters_for_selection(programme=None):
    """Semester-Session combinations to choose from, newest session first.
    With a programme: its own semesters plus the college-wide ones that
    have no programme (those created before programmes were attached)."""
    from django.db.models import Q

    semesters = Semester.objects.select_related('session', 'programme')
    if programme is not None:
        semesters = semesters.filter(Q(programme=programme) | Q(programme__isnull=True))
    return semesters


def get_current_semesters():
    """The distinct semesters currently running for at least one level -
    for views without a single-level context (lecturer workload, results
    fallbacks), where "current" means current for any level.
    """
    semester_ids = LevelSemesterState.objects.filter(pk__in=_current_state_ids()).values_list('semester_id', flat=True)
    return Semester.objects.filter(pk__in=semester_ids).select_related('session')


def get_current_sessions():
    """The distinct sessions with a semester in progress for at least
    one level, newest first. Usually a single session, but two when
    cohorts straddle a session boundary - money/report views should
    aggregate over all of them rather than silently dropping one.
    """
    session_ids = get_current_semesters().values_list('session_id', flat=True)
    return AcademicSession.objects.filter(pk__in=session_ids).order_by('-name')


def get_current_session():
    """The most recent session with a semester in progress for some
    level. Most of the time every level is in the same session; when
    cohorts straddle two sessions this returns the newer one, and
    per-student figures should resolve through the student's level
    instead (get_semester_for_level).
    """
    return get_current_sessions().first()


def get_calendar_events(semesters, *, today=None):
    """Dated milestones for the given semesters - registration opens and
    closes, lectures start, exams begin, the semester ends - sorted by
    date, each tagged with whole ``days_left`` (negative once past) and
    ``is_past``. Semesters with no dates set contribute nothing, so the
    calendar fills in as the Registrar enters dates.
    """
    from django.utils import timezone

    today = today or timezone.localdate()
    events = []
    for semester in semesters:
        milestones = (
            ('Registration opens', semester.registration_start, 'bi-pencil-square'),
            ('Registration closes', semester.registration_end, 'bi-lock'),
            ('Lectures begin', semester.start_date, 'bi-book'),
            ('Examinations begin', semester.exam_start_date, 'bi-file-earmark-text'),
            ('Semester ends', semester.end_date, 'bi-flag'),
        )
        for label, moment, icon in milestones:
            if not moment:
                continue
            day = timezone.localtime(moment).date() if hasattr(moment, 'hour') else moment
            days_left = (day - today).days
            events.append({
                'label': label, 'date': day, 'icon': icon, 'semester': semester,
                'days_left': days_left, 'is_past': days_left < 0,
            })
    events.sort(key=lambda event: event['date'])
    return events


def get_semester_countdown(semesters, *, today=None):
    """What the dashboards' countdown widget shows: the next upcoming
    milestone, the next few after it, and for each semester the days
    until it ends."""
    from django.utils import timezone

    today = today or timezone.localdate()
    semesters = list(semesters)
    events = get_calendar_events(semesters, today=today)
    upcoming = [event for event in events if not event['is_past']]
    ending = [
        {'semester': semester, 'days_left': (semester.end_date - today).days}
        for semester in semesters if semester.end_date
    ]
    return {
        'next_event': upcoming[0] if upcoming else None,
        'upcoming': upcoming[:4],
        'ending': ending,
    }


def get_calendar_activities(session, *, programme=None, department=None, level=None, audience_only=False):
    """A session's calendar. ``audience_only`` is the student view: what
    applies to exactly this programme, department and level (including
    entries left open to everyone). Otherwise the arguments are optional
    staff filters that also keep the open entries.
    """
    from django.db.models import Q

    from .models import CalendarActivity

    qs = CalendarActivity.objects.filter(session=session).select_related('programme', 'department', 'session')
    for field, value in (('programme', programme), ('department', department), ('level', level)):
        everyone = Q(**{f'{field}__isnull': True})
        if value:
            qs = qs.filter(everyone | Q(**{field: value}))
        elif audience_only:
            qs = qs.filter(everyone)
    return qs.order_by('start_date', 'end_date', 'title')


def build_month_grid(activities, *, max_months=24):
    """The calendar view: every month the activities touch, as weeks of
    (day or None, has_activity), with that month's activities listed."""
    import calendar
    import datetime

    spans = set()
    for activity in activities:
        month = activity.start_date.replace(day=1)
        while month <= activity.end_date and len(spans) < max_months:
            spans.add(month)
            month = (month + datetime.timedelta(days=32)).replace(day=1)

    months = []
    for first in sorted(spans):
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        here = [a for a in activities if a.start_date <= last and a.end_date >= first]
        weeks = []
        for week in calendar.Calendar().monthdatescalendar(first.year, first.month):
            weeks.append([
                (day.day, any(a.start_date <= day <= a.end_date for a in here)) if day.month == first.month else None
                for day in week
            ])
        months.append({'first': first, 'weeks': weeks, 'activities': here})
    return months
