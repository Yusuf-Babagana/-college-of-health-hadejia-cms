"""
Read-only queries for the course catalog, course offerings, and
registrations.
"""
from django.db.models import Q

from .models import Course, CourseOffering, CourseRegistration, RegistrationApproval


def get_current_offering_for_course(course):
    """FR-STU-CARRY: the CourseOffering for this exact course in whatever
    semester is currently running for the course's own level (per
    LevelSemesterState) - "the newest instance of this course", used to
    find a fresh offering of a previously-failed course to retake.
    Deliberately resolved via the course's level rather than by ordering
    CourseOffering rows by date, to stay consistent with this codebase's
    per-level (not global) notion of "current semester".
    """
    from apps.academics.selectors import get_semester_for_level

    semester = get_semester_for_level(course.level, course.programme_id)
    if not semester:
        return None
    return CourseOffering.objects.filter(course=course, semester=semester).first()


def get_running_semesters_for_course(course):
    """Every semester a course's students could currently be in. A course
    tied to one programme follows that programme's semester; a course
    with no programme of its own (General Studies, or a department-wide
    course) is taken by students of several programmes, each running their
    own semester - so it spans all of them. Regardless of semester name.
    """
    from apps.academics.selectors import get_current_semesters_for_level, get_semester_for_level

    if course.programme_id:
        semester = get_semester_for_level(course.level, course.programme_id)
        return [semester] if semester else []
    return get_current_semesters_for_level(course.level)


def get_offering_semesters_for_course(course):
    """The semesters this course should be offered in right now: the
    running ones (see get_running_semesters_for_course) whose semester
    name (First/Second) is the one the course is taught in."""
    return [s for s in get_running_semesters_for_course(course) if s.name == course.semester_name]


def get_course_list(*, search=None, department=None, level=None, include_archived=False):
    manager = Course.all_objects if include_archived else Course.objects
    qs = manager.select_related('department')

    if department:
        qs = qs.filter(department_id=department)

    if level:
        qs = qs.filter(level=level)

    if search:
        qs = qs.filter(Q(code__icontains=search) | Q(title__icontains=search))

    return qs


def get_offerings_for_department(department=None, *, semester=None, include_archived=False):
    """Used by the HOD screen - every offering for courses in their
    department, regardless of who's teaching (or not yet assigned).
    Passing department=None (Super Admin oversight) returns offerings
    across every department.
    """
    manager = CourseOffering.all_objects if include_archived else CourseOffering.objects
    qs = manager.select_related('course', 'semester', 'semester__session', 'lecturer', 'lecturer__user')
    if department:
        qs = qs.filter(course__department=department)
    if semester:
        qs = qs.filter(semester=semester)
    return qs


def get_available_offerings_for_student(student, semester):
    """FR-STU-05: offerings a student can register for - their own
    department AND level, the given semester, excluding ones they're
    already actively registered in (those show up under "My Courses"
    instead). A course is also available when either:
      - the student's own department/programme is explicitly listed in
        the course's eligible_departments/eligible_programmes (a course
        cross-listed to specific departments/programmes - e.g. a GST
        course shared by only a few departments), or
      - its department is flagged General Studies (open to every
        student college-wide) - but only as a fallback for courses that
        DON'T have an explicit eligible_departments/eligible_programmes
        list of their own. An HOD narrowing one specific GST course to a
        handful of departments/programmes should actually narrow it, not
        get overridden by the blanket "everyone" default.

    Within their own department, a student only sees courses that either
    have no Programme set (a general/unclassified department course) or
    whose Programme matches their own - a department like Community
    Health can run several programmes (CHEW, JCHEW, ...) with different
    curricula, so "in the department" alone isn't eligibility; a CHEW
    student shouldn't see or register for a JCHEW-only course just
    because both sit under the same department. If the STUDENT has no
    Programme assigned yet, this can't be enforced for them - they fall
    back to seeing every course in their department, same as before
    Programmes existed, until the Registrar assigns them one.

    Computed as two separate queries unioned by pk (rather than one query
    combining multiple M2M lookups with Q/~Q) to avoid Django's usual
    multi-valued-relationship join pitfalls.
    """
    registered_offering_ids = CourseRegistration.objects.filter(
        student=student, status=CourseRegistration.Status.REGISTERED,
    ).values_list('course_offering_id', flat=True)

    base_qs = CourseOffering.objects.filter(
        course__level=student.level, semester=semester,
    ).exclude(pk__in=registered_offering_ids)

    own_department = Q(course__department=student.department)
    if student.programme_id:
        own_department &= Q(course__programme__isnull=True) | Q(course__programme_id=student.programme_id)

    explicit_eligibility = own_department | Q(course__eligible_departments=student.department)
    if student.programme_id:
        explicit_eligibility |= Q(course__eligible_programmes=student.programme_id)
    explicit_ids = set(base_qs.filter(explicit_eligibility).values_list('pk', flat=True))

    blanket_ids = set(
        base_qs.filter(course__department__is_general_studies=True)
        .exclude(course__eligible_departments__isnull=False)
        .exclude(course__eligible_programmes__isnull=False)
        .values_list('pk', flat=True)
    )

    return base_qs.filter(pk__in=explicit_ids | blanket_ids).select_related(
        'course', 'lecturer', 'lecturer__user',
    )


def get_course_offerings_for_programme(offerings_qs, programme):
    """Narrows an already-scoped CourseOffering queryset (e.g. pre-filtered
    to one level/semester by the caller) down to the offerings available
    to one Programme - independent of any specific student.

    This is the single authoritative "which courses does Programme P
    offer" rule, used by the Master Broadsheet's column stage
    (apps.results.selectors.get_master_broadsheet). Priority order,
    matching is_offering_eligible_for_student's programme-facing rule:
      1. Explicit tagging always wins - the course's primary Programme
         is this one, OR this Programme is in the course's
         eligible_programmes (cross-listing, e.g. a course shared by a
         couple of programmes).
      2. Otherwise, the course's department being flagged General
         Studies is only a fallback for courses with NEITHER a primary
         Programme NOR any eligible_programmes of their own - an HOD
         narrowing one specific GST course to particular programmes
         should actually narrow it, not get overridden by the blanket
         "every programme" default.

    Deliberately NOT unified with get_available_offerings_for_student's
    department-based "own department, unclassified course" fallback
    (see that function's docstring) - that fallback exists for
    *registration*, keyed off a specific student's department, and has
    no Programme-only equivalent here: a course can be this Programme's
    without the Programme's own department ever entering into it. Folding
    that fallback into this helper would silently change who can
    register, which is out of scope for a broadsheet's column list.

    Two separate queries unioned by pk (rather than one query combining
    multiple M2M lookups with Q/~Q), matching the pattern used
    throughout this module to avoid Django's usual multi-valued-
    relationship join pitfalls.
    """
    explicit_ids = set(
        offerings_qs.filter(
            Q(course__programme=programme) | Q(course__eligible_programmes=programme),
        ).values_list('pk', flat=True)
    )
    blanket_ids = set(
        offerings_qs.filter(course__department__is_general_studies=True)
        .filter(course__programme__isnull=True)
        .exclude(course__eligible_programmes__isnull=False)
        .values_list('pk', flat=True)
    )
    return offerings_qs.filter(pk__in=explicit_ids | blanket_ids)


def is_offering_eligible_for_student(course_offering, student, *, ignore_level=False):
    """Same eligibility rule as get_available_offerings_for_student,
    evaluated for one already-known offering rather than a queryset -
    used as a server-side check in services.register_course so a direct
    POST can't register a student for a course their programme, level,
    or department doesn't actually make them eligible for, regardless of
    what the "Available Courses" page happened to render.

    ``ignore_level`` relaxes only the level check, for
    services.register_carryover_course: a carryover retake is legitimately
    outside the student's current level by definition, but their
    department/programme/eligible-departments/eligible-programmes
    eligibility still has to hold - e.g. a student who transferred
    department after failing a course shouldn't silently keep carryover
    access to their old department's course.
    """
    course = course_offering.course

    if not ignore_level and course.level != student.level:
        return False

    if course.department_id == student.department_id:
        if not student.programme_id or not course.programme_id or course.programme_id == student.programme_id:
            return True

    if course.eligible_departments.filter(pk=student.department_id).exists():
        return True

    if student.programme_id and course.eligible_programmes.filter(pk=student.programme_id).exists():
        return True

    if (
        course.department.is_general_studies
        and not course.eligible_departments.exists()
        and not course.eligible_programmes.exists()
    ):
        return True

    return False


def get_registered_courses(student, *, semester=None):
    qs = CourseRegistration.objects.filter(
        student=student, status=CourseRegistration.Status.REGISTERED,
    ).select_related('course_offering', 'course_offering__course', 'course_offering__semester', 'course_offering__semester__session')
    if semester:
        qs = qs.filter(course_offering__semester=semester)
    return qs


def get_registration_approval(student, semester):
    return RegistrationApproval.objects.filter(student=student, semester=semester).first()


def is_registration_approved(student, semester):
    """FR-HOD-07: once the HOD has approved a student's registration for
    a semester, self-service add/drop locks for that student - see
    services.register_course/drop_course.
    """
    approval = get_registration_approval(student, semester)
    return bool(approval and approval.is_approved)


def get_registration_approval_queue(department=None, *, semester=None):
    """FR-HOD-07: the HOD's registration-approval queue - one row per
    (student, semester) with at least one active registration in this
    department, each annotated with its RegistrationApproval (or None,
    meaning still pending - approval rows are only created once a
    decision is actually made, see services.approve_registration).
    Passing department=None (Super Admin oversight) spans every
    department, matching get_registrations_for_department.
    """
    registrations = list(
        get_registrations_for_department(department, semester=semester, status=CourseRegistration.Status.REGISTERED)
    )

    groups = {}
    for reg in registrations:
        key = (reg.student_id, reg.course_offering.semester_id)
        group = groups.setdefault(key, {
            'student': reg.student,
            'semester': reg.course_offering.semester,
            'registrations': [],
        })
        group['registrations'].append(reg)

    approvals = {
        (a.student_id, a.semester_id): a
        for a in RegistrationApproval.objects.filter(
            student_id__in={key[0] for key in groups}, semester_id__in={key[1] for key in groups},
        )
    }

    rows = []
    for key, group in groups.items():
        approval = approvals.get(key)
        rows.append({
            'student': group['student'],
            'semester': group['semester'],
            'registrations': group['registrations'],
            'total_units': sum(r.course_offering.course.credit_units for r in group['registrations']),
            'approval': approval,
            'is_approved': bool(approval and approval.is_approved),
        })

    rows.sort(key=lambda row: (row['student'].matric_number, str(row['semester'])))
    return rows


APPROVAL_FILTER_KEYS = ('q', 'programme', 'student_department', 'level', 'session', 'semester_name', 'status')


def filter_approval_rows(rows, filters):
    """Narrow the approval queue. Works on whole rows, never on the
    registrations inside one, so course and unit totals stay complete.
    Unknown or blank filter values are ignored.
    """
    words = filters.get('q', '').lower().split()

    def matches(row):
        student, semester = row['student'], row['semester']
        haystack = f'{student.matric_number} {student.user.get_full_name()}'.lower()
        return (
            all(word in haystack for word in words)
            and filters.get('programme') in ('', None, str(student.programme_id))
            and filters.get('student_department') in ('', None, str(student.department_id))
            and filters.get('level') in ('', None, str(student.level))
            and filters.get('session') in ('', None, str(semester.session_id))
            and filters.get('semester_name') in ('', None, semester.name)
            and filters.get('status') in ('', None, 'approved' if row['is_approved'] else 'pending')
        )

    return [row for row in rows if matches(row)]


def get_class_list_for_offering(course_offering):
    """Every actively-registered student for one course offering - the
    lecturer's "class list".
    """
    return CourseRegistration.objects.filter(
        course_offering=course_offering, status=CourseRegistration.Status.REGISTERED,
    ).select_related('student', 'student__user').order_by('student__matric_number')


def get_department_course_tree(department, *, current_offerings_by_key=None):
    """Every course in a department, grouped Programme -> Level ->
    Semester, for the HOD dashboard and the course-allocation screen -
    replaces a flat course list with the structure the college actually
    plans around (FR: "HOD should see Programme first, Level, Semester
    then the Courses").

    Every level a programme runs (per Programme.duration_levels) and
    both semesters are always included, even with zero courses yet, so
    the tree reads as a skeleton to fill in rather than only showing
    what already exists - e.g. a 2-level Certificate always shows 100 &
    200 Level, never 300+.

    Courses with no Programme set (pre-existing data, or a course that
    deliberately isn't tied to one) are grouped under a trailing "No
    Programme" bucket instead of silently disappearing from the tree,
    covering only the levels that actually have such courses.

    ``current_offerings_by_key``, if given, is a ``{course_id: CourseOffering}``
    map (see get_current_offerings_for_department) used to annotate each
    course with ``.current_offering`` - the allocation screen uses this
    to show "Assign" vs. the already-assigned lecturer without a second
    query per course.
    """
    from apps.admissions.models import Programme
    from apps.core.constants import Level, SemesterName

    courses = list(
        Course.objects.filter(department=department).select_related('programme').order_by('code')
    )

    by_programme = {}
    no_programme_courses = []
    for course in courses:
        if current_offerings_by_key is not None:
            course.current_offering = current_offerings_by_key.get(course.id)
        if course.programme_id:
            by_programme.setdefault(course.programme_id, []).append(course)
        else:
            no_programme_courses.append(course)

    level_labels = dict(Level.choices)

    def build_levels(course_list, level_values):
        # Always cover the requested level span, PLUS any level a course
        # in this bucket is actually tagged with even if it falls outside
        # that span (e.g. a course mis-levelled past its programme's
        # duration) - a stray course must still surface in the tree
        # rather than silently vanish.
        level_values = sorted(set(level_values) | {c.level for c in course_list})
        levels = []
        for level_value in level_values:
            level_courses = [c for c in course_list if c.level == level_value]
            semesters = [
                {
                    'value': sem_value,
                    'label': sem_label,
                    'courses': [c for c in level_courses if c.semester_name == sem_value],
                }
                for sem_value, sem_label in SemesterName.choices
            ]
            levels.append({'value': level_value, 'label': level_labels[level_value], 'semesters': semesters})
        return levels

    # Two groups of programmes get a section:
    #   1. Every active programme under this department - so a
    #      freshly-created programme still shows its empty Level/Semester
    #      skeleton for the HOD to start filling in.
    #   2. Every programme that one of THIS department's courses is
    #      actually assigned to, even if that programme's own
    #      ``department`` is unset (the field is nullable and defaults to
    #      NULL) or points elsewhere, or the programme is inactive.
    #      Without this, a course assigned to such a programme is dropped
    #      from the tree entirely: it's excluded from the "No Programme"
    #      bucket because it HAS a programme, yet group 1 never renders a
    #      section for it.
    programmes_by_id = {
        p.id: p
        for p in Programme.objects.filter(department=department, is_active=True)
    }
    missing_ids = set(by_programme) - set(programmes_by_id)
    if missing_ids:
        for p in Programme.objects.filter(id__in=missing_ids):
            programmes_by_id[p.id] = p

    programmes = sorted(programmes_by_id.values(), key=lambda p: p.name)
    tree = [
        {'programme': programme, 'levels': build_levels(by_programme.get(programme.pk, []), programme.levels)}
        for programme in programmes
    ]

    if no_programme_courses:
        present_levels = sorted({c.level for c in no_programme_courses})
        tree.append({'programme': None, 'levels': build_levels(no_programme_courses, present_levels)})

    return tree


def get_current_offerings_for_department(department):
    """{course_id: CourseOffering} for every course in the department that
    already has an offering in the semester currently running for its own
    level (per LevelSemesterState) - i.e. "has this course actually been
    allocated to a lecturer yet, for the semester it'd be allocated in
    right now". A course with no LevelSemesterState set for its level, or
    no offering yet, simply has no entry.
    """
    from apps.academics.selectors import get_level_semester_states

    # A level can be running several semesters at once (one per programme),
    # so look in all of them - not just whichever came last.
    semester_ids_by_level = {}
    for state in get_level_semester_states():
        semester_ids_by_level.setdefault(state.level, set()).add(state.semester_id)
    if not semester_ids_by_level:
        return {}

    course_ids_by_level = {}
    for course in Course.objects.filter(department=department).values('id', 'level'):
        course_ids_by_level.setdefault(course['level'], []).append(course['id'])

    offerings_by_course_id = {}
    for level, semester_ids in semester_ids_by_level.items():
        course_ids = course_ids_by_level.get(level)
        if not course_ids:
            continue
        offerings = CourseOffering.objects.filter(
            course_id__in=course_ids, semester_id__in=semester_ids,
        ).select_related('lecturer', 'lecturer__user')
        for offering in offerings:
            offerings_by_course_id[offering.course_id] = offering

    return offerings_by_course_id


def get_registrations_for_department(department=None, *, semester=None, status=None):
    """FR-HOD-06: every course registration for offerings in one
    department - the HOD's registration oversight queue. Passing
    department=None (Super Admin oversight) returns registrations
    across every department.
    """
    qs = CourseRegistration.objects.select_related(
        'student', 'student__user', 'student__programme', 'student__department',
        'course_offering', 'course_offering__course',
        'course_offering__semester', 'course_offering__semester__session',
    )
    if department:
        qs = qs.filter(course_offering__course__department=department)
    if semester:
        qs = qs.filter(course_offering__semester=semester)
    if status:
        qs = qs.filter(status=status)
    return qs.order_by('-created_at')


def get_cross_programme_registration_conflicts(*, department=None):
    """Diagnostic report: students actively registered under courses
    tagged with more than one distinct Programme within the same
    department - a person should only be on one programme (see
    is_offering_eligible_for_student), so this is almost always leftover
    from before Programmes existed, or from before the student had one
    assigned to their own record. Not auto-fixed here - staff need to
    look at each case and decide which registration is the mistake (drop
    it via the department's Course Registration Oversight screen, or
    Django admin), since there's no way to know that automatically.

    Passing department=None (Exam Officer/Registrar/Super Admin
    oversight) checks every department; a specific department scopes it
    to just that department's students, for the HOD view.
    """
    qs = CourseRegistration.objects.filter(
        status=CourseRegistration.Status.REGISTERED,
        course_offering__course__programme__isnull=False,
    ).select_related(
        'student', 'student__user', 'student__department',
        'course_offering__course__programme', 'course_offering__semester', 'course_offering__semester__session',
    )
    if department:
        qs = qs.filter(student__department=department)

    by_student = {}
    for reg in qs:
        by_student.setdefault(reg.student_id, {'student': reg.student, 'registrations': []})
        by_student[reg.student_id]['registrations'].append(reg)

    conflicts = []
    for entry in by_student.values():
        programmes = {reg.course_offering.course.programme for reg in entry['registrations']}
        if len(programmes) > 1:
            entry['programmes'] = sorted(programmes, key=lambda p: p.name)
            entry['registrations'].sort(key=lambda r: r.course_offering.course.code)
            conflicts.append(entry)

    conflicts.sort(key=lambda entry: entry['student'].matric_number)
    return conflicts


def get_exam_card_roster(*, session, semester_name, programme, level, department=None):
    """Every active student of one programme and level, with whether each may
    be issued an examination card for that session and semester, and if not,
    why. Same rules the card has always had: the course registration is
    HOD-approved and the examination fee is fully paid.

    Students are matched on their own programme and *current* level. Each
    student appears once, however many semester rows their courses span.
    """
    from apps.finance.selectors import get_exam_card_clearance
    from apps.students.models import Student

    students = Student.objects.filter(
        programme=programme, level=level, status=Student.Status.ACTIVE,
    ).select_related('user', 'department', 'programme').order_by('matric_number')
    if department:
        students = students.filter(department=department)
    students = list(students)

    registrations = {}
    for reg in CourseRegistration.objects.filter(
        student__in=students, status=CourseRegistration.Status.REGISTERED,
        course_offering__semester__session=session, course_offering__semester__name=semester_name,
    ).select_related(
        'course_offering', 'course_offering__course',
        'course_offering__semester', 'course_offering__semester__session',
    ).order_by('course_offering__course__code'):
        registrations.setdefault(reg.student_id, []).append(reg)

    approved = set(
        RegistrationApproval.objects.filter(
            student__in=students, status=RegistrationApproval.Status.APPROVED,
            semester__session=session, semester__name=semester_name,
        ).values_list('student_id', 'semester_id')
    )

    rows = []
    for student in students:
        regs = registrations.get(student.pk, [])
        reason = ''
        if not regs:
            reason = 'No course registration'
        elif any((student.pk, r.course_offering.semester_id) not in approved for r in regs):
            reason = 'Registration not yet approved'
        else:
            clearance = get_exam_card_clearance(student, session)
            if not clearance['unlocked']:
                reason = 'Examination fee not fully paid' if clearance['invoices'] else 'Examination fee not yet billed'
        rows.append({
            'student': student,
            'registrations': regs,
            'semester': regs[0].course_offering.semester if regs else None,
            'total_units': sum(r.course_offering.course.credit_units for r in regs),
            'eligible': not reason,
            'reason': reason,
        })
    return rows


def get_class_group(course_offering):
    """The offerings that are really one class for this lecturer: a shared
    course (General Studies, or a department-wide one) has an offering in
    each programme's semester, all for the same session and semester name.

    Allocating a lecturer sets only one of those offerings, so a shared
    course also takes in the ones nobody is allocated to - but only while
    this lecturer is the sole one on the class, so that separately
    allocated sections are never mixed.
    """
    if not course_offering.lecturer_id:
        return [course_offering]
    same_class = CourseOffering.objects.filter(
        course_id=course_offering.course_id,
        semester__session_id=course_offering.semester.session_id,
        semester__name=course_offering.semester.name,
    )
    mine = Q(lecturer_id=course_offering.lecturer_id)
    others = same_class.filter(lecturer__isnull=False).exclude(lecturer_id=course_offering.lecturer_id)
    if not course_offering.course.programme_id and not others.exists():
        mine |= Q(lecturer__isnull=True)
    return list(
        same_class.filter(mine).select_related('course', 'semester', 'semester__session')
    ) or [course_offering]


def get_class_list_for_offerings(offerings):
    """Registrations across a class group, one per student, by matric number."""
    registrations = CourseRegistration.objects.filter(
        course_offering__in=offerings, status=CourseRegistration.Status.REGISTERED,
    ).select_related(
        'student', 'student__user', 'student__programme', 'student__department',
    ).order_by('student__matric_number', 'created_at')
    unique = {}
    for registration in registrations:
        unique.setdefault(registration.student_id, registration)
    return list(unique.values())


def get_lecturer_class_groups(lecturer, *, semesters=None):
    """A lecturer's allocated courses as classes: one entry per course,
    session and semester name, however many offerings make it up."""
    offerings = CourseOffering.objects.filter(lecturer=lecturer).select_related(
        'course', 'course__department', 'semester', 'semester__session',
    ).order_by('-semester__session__name', 'course__code', 'semester__name')
    if semesters is not None:
        offerings = offerings.filter(semester__in=semesters)

    groups = {}
    for offering in offerings:
        key = (offering.course_id, offering.semester.session_id, offering.semester.name)
        groups.setdefault(key, {'offering': offering, 'offerings': []})['offerings'].append(offering)
    for group in groups.values():
        group['offerings'] = get_class_group(group['offering'])
        group['student_count'] = len(get_class_list_for_offerings(group['offerings']))
    return list(groups.values())


def get_lecturer_classes(lecturer, *, semesters=None):
    """One offering per class the lecturer teaches, carrying the whole
    class's figures: class_count, class_capacity and class_semesters."""
    classes = []
    for group in get_lecturer_class_groups(lecturer, semesters=semesters):
        offering = group['offering']
        offering.class_count = group['student_count']
        offering.class_capacity = sum(o.capacity for o in group['offerings'])
        offering.class_semesters = sorted((o.semester for o in group['offerings']), key=str)
        classes.append(offering)
    return classes


def get_lecturer_offering_ids(lecturer):
    """Every offering the lecturer is responsible for, including a shared
    class's unallocated offerings (see get_class_group)."""
    return [o.pk for group in get_lecturer_class_groups(lecturer) for o in group['offerings']]
