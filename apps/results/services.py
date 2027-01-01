"""
Business logic for grade entry, review, and publishing. This is the one
place the Grade status machine transitions - draft/rejected (lecturer
editable) -> submitted (locked, awaiting HOD) -> approved/rejected (HOD
decision) -> published (Exam Officer, visible to the student).
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Grade, ScoreSheetReview


def sync_grades_for_offering(course_offering):
    """Ensures every actively-registered student has a Grade row (Draft)
    for the lecturer to fill in. Safe to call repeatedly - only creates
    rows that don't already exist.
    """
    from apps.courses.selectors import get_class_group, get_class_list_for_offerings

    group = get_class_group(course_offering)
    existing_ids = set(
        Grade.objects.filter(course_offering__in=group).values_list('student_id', flat=True)
    )
    # Each grade stays on the offering the student actually registered on.
    Grade.objects.bulk_create([
        Grade(course_offering_id=reg.course_offering_id, student=reg.student)
        for reg in get_class_list_for_offerings(group) if reg.student_id not in existing_ids
    ])


def submit_grades(course_offering):
    """Lecturer submits every editable (draft/rejected) grade for this
    class at once - locking them for HOD review.
    """
    from apps.courses.selectors import get_class_group

    grades = Grade.objects.filter(
        course_offering__in=get_class_group(course_offering),
        status__in=[Grade.Status.DRAFT, Grade.Status.REJECTED],
    )
    return grades.update(status=Grade.Status.SUBMITTED, submitted_at=timezone.now())


def score_sheet_token(grades):
    """Fingerprint of exactly what the HOD was shown, so a decision can't
    land on a sheet that changed after the page was opened (a late
    registration submitted afterwards, or an unlock and resubmission).
    """
    latest = max((g.submitted_at for g in grades if g.submitted_at), default=None)
    return f'{len(grades)}:{latest.isoformat() if latest else ""}'


@transaction.atomic
def review_score_sheet(course_offering, *, approve, reviewer, reason='', expected_token=None):
    """FR: the HOD approves or rejects a whole submitted score sheet - every
    submitted grade of one course offering, never student by student.
    """
    reason = reason.strip()[:255]
    if not approve and not reason:
        raise ValidationError('Give a reason for rejecting this score sheet.')

    grades = list(
        Grade.objects.select_for_update().filter(course_offering=course_offering, status=Grade.Status.SUBMITTED)
    )
    if not grades:
        raise ValidationError('This score sheet has no submission awaiting review - it may already be decided.')
    if expected_token is not None and expected_token != score_sheet_token(grades):
        raise ValidationError('This score sheet changed after you opened it. Review it again before deciding.')

    now = timezone.now()
    updated = Grade.objects.filter(
        pk__in=[g.pk for g in grades], status=Grade.Status.SUBMITTED,
    ).update(
        status=Grade.Status.APPROVED if approve else Grade.Status.REJECTED,
        reviewed_at=now, reviewed_by=reviewer, review_comment='' if approve else reason, updated_at=now,
    )
    if updated != len(grades):
        raise ValidationError('This score sheet was reviewed by someone else. Reload and check it.')

    return ScoreSheetReview.objects.create(
        course_offering=course_offering,
        decision=ScoreSheetReview.Decision.APPROVED if approve else ScoreSheetReview.Decision.REJECTED,
        reviewed_by=reviewer,
        reason='' if approve else reason,
        student_count=updated,
        submitted_at=max((g.submitted_at for g in grades if g.submitted_at), default=None),
    )


def publish_grades_for_offerings(course_offerings):
    """FR-EXM: only the Exam Officer publishes results. Select/Mark-all
    publish - bulk-publishes every HOD-approved grade across however many
    course offerings were selected, in one UPDATE, so compiling
    thousands of results doesn't mean one click per course offering.
    """
    grades = Grade.objects.filter(course_offering__in=course_offerings, status=Grade.Status.APPROVED)
    return grades.update(status=Grade.Status.PUBLISHED, published_at=timezone.now())


def unlock_grade(grade, *, comment=''):
    """FR-EXM-04: Exam Officer's rectification override - reopens a
    grade in ANY locked state (submitted, HOD-approved/rejected, or
    even already-published) back to Draft so the original lecturer can
    correct and resubmit it. Unlike the HOD's review_grade() reject,
    this works after the normal pipeline has already moved past HOD
    review, for errors/disputes caught later.
    """
    if grade.status == Grade.Status.DRAFT:
        raise ValidationError('This grade is already editable.')

    grade.status = Grade.Status.DRAFT
    grade.submitted_at = None
    grade.reviewed_at = None
    grade.reviewed_by = None
    grade.review_comment = comment
    grade.published_at = None
    grade.save(update_fields=[
        'status', 'submitted_at', 'reviewed_at', 'reviewed_by', 'review_comment', 'published_at', 'updated_at',
    ])
    return grade
