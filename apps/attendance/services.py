from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.courses.selectors import get_class_list_for_offerings

from .models import AttendanceRecord, AttendanceSession


@transaction.atomic
def save_attendance(offerings, *, date, period, statuses, marked_by):
    """Record one class meeting. ``offerings`` is the lecturer's class group
    (a shared course can have one offering per programme's semester); each
    student's mark is filed under the offering they registered for. Saving
    the same date and period again corrects it rather than adding a copy.

    ``statuses`` maps student pk (str) to a status. Anyone not registered for
    the class is ignored. Returns the number of students recorded.
    """
    if date > timezone.localdate():
        raise ValidationError('Attendance cannot be taken for a future date.')
    valid = set(AttendanceRecord.Status.values)

    sessions = {}
    saved = 0
    for registration in get_class_list_for_offerings(offerings):
        status = statuses.get(str(registration.student_id))
        if status not in valid:
            continue
        # A student already marked for this class under a sibling offering
        # (their registration moved) keeps that one record.
        record = AttendanceRecord.objects.filter(
            student_id=registration.student_id, session__course_offering__in=offerings,
            session__date=date, session__period=period,
        ).first()
        if record:
            record.status = status
            record.save(update_fields=['status', 'updated_at'])
        else:
            offering_id = registration.course_offering_id
            if offering_id not in sessions:
                sessions[offering_id], _ = AttendanceSession.objects.get_or_create(
                    course_offering_id=offering_id, date=date, period=period,
                    defaults={'marked_by': marked_by},
                )
            AttendanceRecord.objects.create(
                session=sessions[offering_id], student_id=registration.student_id, status=status,
            )
        saved += 1
    if not saved:
        raise ValidationError('No attendance was marked.')
    AttendanceSession.objects.filter(course_offering__in=offerings, date=date, period=period).update(
        marked_by=marked_by, updated_at=timezone.now(),
    )
    return saved
