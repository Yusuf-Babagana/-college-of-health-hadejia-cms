"""
A shared course (no programme of its own) has one CourseOffering per
programme semester. The lecturer's counts, class list and score sheet must
cover every registration in that class, including offerings nobody was
explicitly allocated to.
"""
from django.urls import reverse

from apps.core.constants import Role
from apps.courses.models import CourseOffering
from apps.dashboard import test_enhancements
from apps.dashboard.tests import User
from apps.lecturers.models import Lecturer
from apps.results.models import Grade


class UnassignedSiblingOfferingTests(test_enhancements.SharedClassTests):
    """Reruns every SharedClassTests case too, with one offering left unallocated."""

    def setUp(self):
        super().setUp()
        self.general.lecturer = None
        self.general.save()
        self.everyone = {self.student, self.outsider}

    # Both need the sibling allocated to the lecturer to mean anything.
    def mark(self, user=None, offering=None, **extra):
        return super().mark(user=user, offering=offering if offering != self.general else None, **extra)

    def test_attendance_is_filed_per_offering_without_duplicates(self):
        groups = self.login(self.lecturer_user).get(reverse('attendance:class_list')).context['groups']
        self.assertEqual([g['student_count'] for g in groups], [2])
        self.mark()
        self.assertEqual(
            {(r.student, r.session.course_offering) for r in self.records()},
            {(self.student, self.nursing), (self.outsider, self.general)},
        )

    def records(self):
        from apps.attendance.models import AttendanceRecord
        return AttendanceRecord.objects.all()

    def test_class_list_combines_every_programme(self):
        client = self.login(self.lecturer_user)
        response = client.get(reverse('results:class_list', args=[self.nursing.pk]))
        self.assertEqual({r.student for r in response.context['registrations']}, self.everyone)

    def test_counts_match_the_class_list(self):
        client = self.login(self.lecturer_user)
        dashboard = client.get(reverse('dashboard:lecturer'))
        self.assertEqual([o.class_count for o in dashboard.context['assigned_offerings']], [2])
        self.assertEqual(dashboard.context['total_students'], 2)
        self.assertEqual(dashboard.context['total_courses'], 1)
        courses = client.get(reverse('results:lecturer_offerings'))
        self.assertEqual([o.class_count for o in courses.context['offerings']], [2])

    def test_grades_are_entered_submitted_and_returned_for_the_whole_class(self):
        client = self.login(self.lecturer_user)
        url = reverse('results:grade_entry', args=[self.nursing.pk])
        formset = client.get(url).context['formset']
        self.assertEqual({f.instance.student for f in formset.forms}, self.everyone)
        # Each grade stays on the offering the student registered on.
        self.assertEqual(
            {(g.student, g.course_offering) for g in Grade.objects.all()},
            {(self.student, self.nursing), (self.outsider, self.general)},
        )
        data = {'grades-TOTAL_FORMS': 2, 'grades-INITIAL_FORMS': 2}
        for index, form in enumerate(formset.forms):
            data.update({
                f'grades-{index}-id': form.instance.pk, f'grades-{index}-ca1_score': '15',
                f'grades-{index}-ca2_score': '10', f'grades-{index}-exam_score': '40',
            })
        self.assertEqual(client.post(url, data).status_code, 302)
        client.post(reverse('results:submit_grades', args=[self.nursing.pk]))
        self.assertEqual(Grade.objects.filter(status=Grade.Status.SUBMITTED).count(), 2)
        self.assertEqual(len(client.get(url).context['locked_grades']), 2)

        Grade.objects.filter(course_offering=self.general).update(status=Grade.Status.REJECTED)
        dashboard = client.get(reverse('dashboard:lecturer'))
        self.assertEqual(dashboard.context['pending_grade_entries'], 1)
        self.assertEqual(dashboard.context['nav_counts']['grade_returned'], 1)

    def test_a_second_lecturers_offering_is_never_absorbed(self):
        user = User.objects.create_user(username='second.lect', password='x', role=Role.LECTURER)
        second = Lecturer.objects.create(user=user, department=self.gns)
        self.general.lecturer = second
        self.general.save()
        response = self.login(self.lecturer_user).get(reverse('results:class_list', args=[self.nursing.pk]))
        self.assertEqual({r.student for r in response.context['registrations']}, {self.student})

    def test_unallocated_offerings_are_not_shared_between_two_lecturers(self):
        user = User.objects.create_user(username='third.lect', password='x', role=Role.LECTURER)
        third = Lecturer.objects.create(user=user, department=self.gns)
        from apps.academics.models import Semester
        extra = Semester.objects.create(
            session=self.session, name=self.semester.name, programme=self.other_programme(),
        )
        CourseOffering.objects.create(course=self.gst, semester=extra, lecturer=third, capacity=50)
        response = self.login(self.lecturer_user).get(reverse('results:class_list', args=[self.nursing.pk]))
        self.assertEqual({r.student for r in response.context['registrations']}, {self.student})

    def other_programme(self):
        from apps.admissions.models import Programme
        return Programme.objects.create(name='Second Test Programme')

    def test_programme_courses_do_not_absorb_unallocated_offerings(self):
        self.gst.programme = self.programme
        self.gst.save()
        response = self.login(self.lecturer_user).get(reverse('results:class_list', args=[self.nursing.pk]))
        self.assertEqual({r.student for r in response.context['registrations']}, {self.student})

    def test_report_command_finds_nothing_hidden(self):
        from io import StringIO

        from django.core.management import call_command

        output = StringIO()
        call_command('inspect_class_registrations', 'GNX 101', stdout=output)
        self.assertIn('class list / count for this lecturer: 2 (this offering alone: 1)', output.getvalue())
        self.assertIn('Every active registration appears', output.getvalue())
