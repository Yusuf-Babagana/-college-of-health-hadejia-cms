from django.core.management.base import BaseCommand

from apps.courses import selectors
from apps.courses.models import Course, CourseOffering, CourseRegistration


class Command(BaseCommand):
    help = (
        'Read-only. Compares the registrations in the database with what each lecturer\'s class '
        'list shows, per course, and flags registrations that no lecturer can see.'
    )

    def add_arguments(self, parser):
        parser.add_argument('codes', nargs='+', help='Course codes, e.g. "GNS 111" "ANP 111".')

    def handle(self, *args, codes, **options):
        for code in codes:
            wanted = code.replace(' ', '').upper()
            matches = [c for c in Course.all_objects.all() if c.code.replace(' ', '').upper() == wanted]
            if not matches:
                self.stdout.write(self.style.ERROR(f'\n{code}: no such course.'))
            for course in matches:
                self.report(course)

    def report(self, course):
        self.stdout.write(self.style.MIGRATE_HEADING(f'\n{course.code} - {course.title}'))
        self.stdout.write(
            f'  Department: {course.department.code} | Programme: {course.programme or "none (shared)"}'
        )
        offerings = list(
            CourseOffering.all_objects.filter(course=course).select_related(
                'course', 'semester', 'semester__session', 'lecturer', 'lecturer__user',
            )
        )
        active = CourseRegistration.objects.filter(
            course_offering__in=offerings, status=CourseRegistration.Status.REGISTERED,
        )

        visible = set()
        for offering in offerings:
            lecturer = offering.lecturer
            name = (lecturer.user.get_full_name() or lecturer.user.username) if lecturer else 'NOT ALLOCATED'
            count = active.filter(course_offering=offering).count()
            self.stdout.write(
                f'  {offering.semester}{" (ARCHIVED)" if offering.is_deleted else ""}: '
                f'{count} registered, lecturer: {name}'
            )
            if lecturer and not offering.is_deleted:
                group = selectors.get_class_group(offering)
                visible.update(
                    CourseRegistration.objects.filter(
                        course_offering__in=group, status=CourseRegistration.Status.REGISTERED,
                    ).values_list('pk', flat=True)
                )
                shown = len(selectors.get_class_list_for_offerings(group))
                self.stdout.write(f'      class list / count for this lecturer: {shown} (this offering alone: {count})')

        students = active.values('student_id').distinct().count()
        self.stdout.write(f'  TOTAL: {students} student(s), {active.count()} active registration(s).')
        if active.count() > students:
            self.stdout.write(self.style.WARNING(
                f'  {active.count() - students} duplicate registration(s): a student is registered on '
                'more than one offering of this course (possibly a retake in another session).'
            ))
        hidden = active.exclude(pk__in=visible).select_related(
            'student', 'student__programme', 'course_offering__semester', 'course_offering__semester__session',
        )
        if not hidden:
            self.stdout.write(self.style.SUCCESS('  Every active registration appears on a lecturer\'s class list.'))
            return
        self.stdout.write(self.style.WARNING(f'  {len(hidden)} registration(s) on NO lecturer\'s class list:'))
        for reg in hidden:
            self.stdout.write(
                f'      {reg.student.matric_number} | {reg.student.programme or "no programme"} | '
                f'{reg.course_offering.semester}'
            )
