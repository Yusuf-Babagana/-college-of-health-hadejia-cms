from django.db.models import Q

from apps.core.constants import Role

from .models import Document

STUDENT_AUDIENCES = (Document.Audience.STUDENTS, Document.Audience.BOTH)
LECTURER_AUDIENCES = (Document.Audience.LECTURERS, Document.Audience.BOTH)


def _registered_courses(student):
    from apps.courses.models import CourseRegistration

    return CourseRegistration.objects.filter(
        student=student, status=CourseRegistration.Status.REGISTERED,
    ).values('course_offering__course_id')


def _general_studies_q(student):
    """General Studies e-books for a student's registered GnS courses: those
    filed under the course, and those filed under a General Studies
    department with no particular course."""
    from apps.courses.models import Course

    courses = Course.objects.filter(pk__in=_registered_courses(student), department__is_general_studies=True)
    return Q(audience__in=STUDENT_AUDIENCES) & (
        Q(course__in=courses) | Q(course__isnull=True, department__in=courses.values('department_id'))
    )


def get_documents_for_user(user):
    """What this user may open. Students: their department's student-facing
    e-books and those of courses they're registered for. Lecturers: their
    department's lecturer-facing ones, those of courses they teach, and
    their own uploads. HODs: also everything in their department. The system
    administrator: everything.
    """
    from apps.courses.models import CourseOffering

    qs = Document.objects.select_related('department', 'uploaded_by', 'course', 'course__programme')
    if user.is_super_admin:
        return qs
    if user.role == Role.STUDENT:
        student = getattr(user, 'student_profile', None)
        if not student:
            return qs.none()
        return qs.filter(
            Q(department_id=student.department_id, audience__in=STUDENT_AUDIENCES)
            | Q(course__in=_registered_courses(student), audience__in=STUDENT_AUDIENCES)
            | _general_studies_q(student)
        )
    if user.role in (Role.LECTURER, Role.HOD):
        lecturer = getattr(user, 'lecturer_profile', None)
        if not lecturer:
            return qs.none()
        taught = CourseOffering.objects.filter(lecturer=lecturer).values('course_id')
        own_department = Q(department_id=lecturer.department_id)
        if user.role == Role.LECTURER:
            own_department &= Q(audience__in=LECTURER_AUDIENCES)
        return qs.filter(own_department | Q(course__in=taught) | Q(uploaded_by=user))
    return qs.none()


def get_general_studies_documents(student):
    return Document.objects.select_related('course', 'department').filter(_general_studies_q(student))


def search_documents(documents, *, query='', course=None, department=None, programme=None):
    """Narrow an already permission-scoped queryset. Every word of ``query``
    has to match somewhere."""
    for word in query.split():
        documents = documents.filter(
            Q(title__icontains=word) | Q(description__icontains=word)
            | Q(course__code__icontains=word) | Q(course__title__icontains=word)
            | Q(course__programme__name__icontains=word) | Q(course__programme__short_code__icontains=word)
            | Q(department__name__icontains=word) | Q(department__code__icontains=word)
        )
    if course:
        documents = documents.filter(course_id=course)
    if department:
        documents = documents.filter(department_id=department)
    if programme:
        documents = documents.filter(
            Q(course__programme_id=programme) | Q(course__eligible_programmes=programme),
        )
    return documents.distinct()
