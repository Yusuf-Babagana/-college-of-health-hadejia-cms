from django.db.models import Q

from apps.core.constants import Role

from .models import Document


def get_documents_for_user(user):
    """What this user may see and download: students get their own
    department's student-facing PDFs; lecturers get their department's
    lecturer-facing PDFs plus anything they uploaded; an HOD sees
    everything in their department."""
    qs = Document.objects.select_related('department', 'uploaded_by')
    if user.role == Role.STUDENT:
        student = getattr(user, 'student_profile', None)
        if not student:
            return qs.none()
        return qs.filter(
            department_id=student.department_id,
            audience__in=(Document.Audience.STUDENTS, Document.Audience.BOTH),
        )
    if user.role in (Role.LECTURER, Role.HOD):
        lecturer = getattr(user, 'lecturer_profile', None)
        if not lecturer:
            return qs.none()
        if user.role == Role.HOD:
            return qs.filter(department_id=lecturer.department_id)
        return qs.filter(
            Q(department_id=lecturer.department_id,
              audience__in=(Document.Audience.LECTURERS, Document.Audience.BOTH))
            | Q(uploaded_by=user)
        )
    return qs.none()
