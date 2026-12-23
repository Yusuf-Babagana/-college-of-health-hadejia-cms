from .models import AttendanceRecord


def get_marks(offerings, *, date, period):
    """{student pk: status} already recorded for one class meeting."""
    return dict(
        AttendanceRecord.objects.filter(
            session__course_offering__in=offerings, session__date=date, session__period=period,
        ).values_list('student_id', 'status')
    )


def get_attendance_summary(offerings, registrations):
    """One row per registered student, plus the list of class meetings held.
    Present and Late count as attended; Excused classes are left out of that
    student's percentage.
    """
    counts, meetings = {}, set()
    for student_id, status, date, period in AttendanceRecord.objects.filter(
        session__course_offering__in=offerings,
    ).values_list('student_id', 'status', 'session__date', 'session__period'):
        meetings.add((date, period))
        counts.setdefault(student_id, dict.fromkeys(AttendanceRecord.Status.values, 0))[status] += 1

    rows = []
    for registration in registrations:
        tally = counts.get(registration.student_id) or dict.fromkeys(AttendanceRecord.Status.values, 0)
        attended = tally['present'] + tally['late']
        countable = attended + tally['absent']
        rows.append({
            'student': registration.student,
            **tally,
            'percentage': round(100 * attended / countable) if countable else None,
        })
    return rows, sorted(meetings, reverse=True)
