from django.conf import settings


def site_context(request):
    """Expose college identity constants to every template."""
    return {
        'COLLEGE_NAME': settings.COLLEGE_NAME,
        'COLLEGE_SHORT_NAME': settings.COLLEGE_SHORT_NAME,
    }


def notifications(request):
    """The bell in the top bar and the sidebar badges: what is waiting for
    the signed-in user to act on. Counts are derived live from the work
    queues themselves (nothing to mark read - an item disappears once it
    has been dealt with).

    ``nav_notifications`` is a list of ``{label, count, url, icon}`` (only
    non-zero entries); ``nav_notification_total`` their sum; ``nav_counts``
    maps a key (``registrations``, ``grade_review``, ...) to its count for
    sidebar badges.
    """
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}

    from django.urls import reverse

    from .constants import Role

    role = Role.SUPER_ADMIN if user.is_superuser and not user.role else user.role
    items = []

    def add(key, label, count, url_name, icon):
        if count:
            items.append({'key': key, 'label': label, 'count': count, 'url': reverse(url_name), 'icon': icon})

    def department_of(user):
        profile = getattr(user, 'lecturer_profile', None)
        return profile.department if profile else None

    def pending_registrations(department):
        from apps.courses.selectors import get_registration_approval_queue

        return sum(1 for row in get_registration_approval_queue(department) if not row['is_approved'])

    try:
        if role == Role.HOD:
            department = department_of(user)
            if department:
                from apps.results.selectors import get_pending_score_sheets

                add('registrations', 'Course registrations awaiting approval',
                    pending_registrations(department), 'courses:registration_approvals', 'bi-patch-check')
                add('grade_review', 'Score sheets awaiting your review',
                    len(get_pending_score_sheets(department)),
                    'results:grade_review_list', 'bi-clipboard-check')
        elif role == Role.ACADEMIC_AFFAIRS:
            add('registrations', 'Course registrations awaiting approval',
                pending_registrations(None), 'courses:registration_approvals', 'bi-patch-check')
        elif role == Role.EXAM_OFFICER:
            from apps.results.models import Grade

            add('collation', 'Grades awaiting collation',
                Grade.objects.filter(status=Grade.Status.SUBMITTED).count(),
                'results:grade_collation_list', 'bi-collection')
            add('publish', 'Approved results ready to publish',
                Grade.objects.filter(status=Grade.Status.APPROVED).count(),
                'results:approved_grade_list', 'bi-broadcast')
        elif role == Role.LECTURER:
            from apps.courses.selectors import get_lecturer_offering_ids
            from apps.results.models import Grade

            profile = getattr(user, 'lecturer_profile', None)
            if profile:
                add('grade_returned', 'Grades returned for correction',
                    Grade.objects.filter(
                        course_offering__in=get_lecturer_offering_ids(profile), status=Grade.Status.REJECTED,
                    ).count(), 'results:lecturer_offerings', 'bi-arrow-return-left')
        elif role == Role.BURSAR:
            from apps.finance.models import Payment

            add('payments', 'Online payments awaiting verification',
                Payment.objects.filter(method=Payment.Method.ONLINE, status=Payment.Status.PENDING).count(),
                'finance:payment_list', 'bi-credit-card')
        elif role == Role.STUDENT:
            student = getattr(user, 'student_profile', None)
            if student:
                from apps.finance.selectors import get_outstanding_balance_for_student

                if get_outstanding_balance_for_student(student):
                    add('fees', 'You have unpaid fees', 1, 'finance:my_invoices', 'bi-cash-coin')
        elif role == Role.SUPER_ADMIN:
            from apps.results.models import Grade

            add('registrations', 'Course registrations awaiting approval',
                pending_registrations(None), 'courses:registration_approvals', 'bi-patch-check')
            add('grade_review', 'Score sheets awaiting HOD review',
                Grade.objects.filter(status=Grade.Status.SUBMITTED)
                .order_by().values('course_offering').distinct().count(),
                'results:grade_review_list', 'bi-clipboard-check')
    except Exception:  # the bell must never take a page down
        items = []

    return {
        'nav_notifications': items,
        'nav_notification_total': sum(item['count'] for item in items),
        'nav_counts': {item['key']: item['count'] for item in items},
    }
