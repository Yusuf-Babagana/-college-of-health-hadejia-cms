"""
End-to-end tests for: score comments and whole-sheet HOD review, transcript
restriction, ICT password reset, registration approval filters and bulk
approval, the academic calendar, attendance, combined General Studies class
lists, and e-book access, viewing, search and storage.
"""
import datetime
import os
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from reportlab.pdfgen import canvas

from apps.academics.models import CalendarActivity, LevelSemesterState, Semester
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.core.constants import Level, Role, SemesterName
from apps.core.models import AuditLog
from apps.courses import services as course_services
from apps.courses.models import Course, CourseOffering, RegistrationApproval
from apps.departments.models import Department
from apps.documents.models import Document
from apps.results.models import Grade, ScoreSheetReview

from .tests import PortalTestBase, User


def real_pdf(text='Hello', pages=2):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    for number in range(pages):
        pdf.drawString(72, 720, f'{text} {number + 1}')
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


class ScoreSheetTests(PortalTestBase):

    def setUp(self):
        self.offering.lecturer = self.lecturer
        self.offering.save()
        for student in (self.student, self.classmate):
            course_services.register_course(student=student, course_offering=self.offering)

    def enter_scores(self, comments=('Good practical work', '')):
        client = self.login(self.lecturer_user)
        url = reverse('results:grade_entry', args=[self.offering.pk])
        formset = client.get(url).context['formset']
        data = {'grades-TOTAL_FORMS': len(formset.forms), 'grades-INITIAL_FORMS': len(formset.forms)}
        for index, form in enumerate(formset.forms):
            data.update({
                f'grades-{index}-id': form.instance.pk, f'grades-{index}-ca1_score': '15',
                f'grades-{index}-ca2_score': '10', f'grades-{index}-exam_score': '40',
                f'grades-{index}-lecturer_comment': comments[index],
            })
        self.assertEqual(client.post(url, data).status_code, 302)
        client.post(reverse('results:submit_grades', args=[self.offering.pk]))
        return client

    def decide(self, decision, token=None, reason=''):
        client = self.login(self.hod_user)
        page = client.get(reverse('results:score_sheet_review', args=[self.offering.pk]))
        return client.post(reverse(f'results:{decision}_score_sheet', args=[self.offering.pk]), {
            'token': page.context['token'] if token is None else token, 'reason': reason,
        }, follow=True)

    def statuses(self):
        return set(Grade.objects.values_list('status', flat=True))

    def test_comment_is_optional_saved_and_shown(self):
        lecturer = self.enter_scores()
        comments = dict(Grade.objects.values_list('student_id', 'lecturer_comment'))
        self.assertEqual(sorted(comments.values()), ['', 'Good practical work'])
        self.assertEqual({g.total_score for g in Grade.objects.all()}, {65})
        for client, url in (
            (lecturer, reverse('results:grade_entry', args=[self.offering.pk])),
            (self.login(self.hod_user), reverse('results:score_sheet_review', args=[self.offering.pk])),
        ):
            self.assertContains(client.get(url), 'Good practical work')

    def test_hod_sees_one_sheet_per_submission_and_approves_it_whole(self):
        self.enter_scores()
        sheets = self.login(self.hod_user).get(reverse('results:grade_review_list')).context['sheets']
        self.assertEqual([(s['offering'], s['student_count']) for s in sheets], [(self.offering, 2)])
        self.assertContains(self.login(self.hod_user).get(reverse('dashboard:hod')), 'View Score Sheet')

        self.decide('approve')
        self.assertEqual(self.statuses(), {Grade.Status.APPROVED})
        review = ScoreSheetReview.objects.get()
        self.assertEqual((review.reviewed_by, review.student_count, review.decision), (self.hod_user, 2, 'approved'))

        response = self.decide('approve')  # a second decision changes nothing
        self.assertContains(response, 'no submission awaiting review')
        self.assertEqual(ScoreSheetReview.objects.count(), 1)

    def test_rejection_needs_a_reason_and_returns_the_sheet_to_the_lecturer(self):
        self.enter_scores()
        self.decide('reject', reason='  ')
        self.assertEqual(self.statuses(), {Grade.Status.SUBMITTED})

        self.decide('reject', reason='Exam scores look swapped')
        self.assertEqual(self.statuses(), {Grade.Status.REJECTED})
        page = self.login(self.lecturer_user).get(reverse('results:grade_entry', args=[self.offering.pk]))
        self.assertContains(page, 'Exam scores look swapped')

        self.enter_scores()  # correct and resubmit
        self.decide('approve')
        self.assertEqual(self.statuses(), {Grade.Status.APPROVED})
        self.assertEqual(ScoreSheetReview.objects.count(), 2)

    def test_stale_review_page_cannot_decide(self):
        self.enter_scores()
        response = self.decide('approve', token='1:2000-01-01T00:00:00')
        self.assertContains(response, 'changed after you opened it')
        self.assertEqual(self.statuses(), {Grade.Status.SUBMITTED})

    def test_only_the_right_hod_can_review(self):
        self.enter_scores()
        url = reverse('results:approve_score_sheet', args=[self.offering.pk])
        for user in (self.lecturer_user, self.student.user):
            self.assertEqual(self.login(user).post(url).status_code, 403)
        from apps.lecturers.models import Lecturer
        other = User.objects.create_user(username='hod.pha', password='x', role=Role.HOD)
        Lecturer.objects.create(user=other, department=self.other_dept)
        self.assertEqual(self.login(other).post(url).status_code, 404)
        self.assertEqual(self.statuses(), {Grade.Status.SUBMITTED})


class TranscriptTests(PortalTestBase):

    def test_students_cannot_generate_a_transcript(self):
        client = self.login(self.student.user)
        self.assertEqual(client.get(reverse('results:my_transcript')).status_code, 403)
        url = reverse('results:student_transcript', args=[self.student.pk])
        self.assertEqual(client.get(url).status_code, 403)
        for page in ('dashboard:student', 'results:my_results'):
            self.assertNotContains(client.get(reverse(page)), 'Transcript')

    def test_exam_officer_still_can(self):
        officer = User.objects.create_user(username='exams', password='x', role=Role.EXAM_OFFICER)
        url = reverse('results:student_transcript', args=[self.student.pk])
        self.assertEqual(self.login(officer).get(url)['Content-Type'], 'application/pdf')


class PasswordResetTests(PortalTestBase):

    def setUp(self):
        self.ict = User.objects.create_user(username='ict', password='x', role=Role.ICT_ADMIN)
        self.url = reverse('accounts:reset_student_password', args=[self.student.pk])

    def test_search_by_matric_and_full_name(self):
        client = self.login(self.ict)
        search = reverse('accounts:student_password_reset')
        for query in (self.student.matric_number, 'Test s1'):
            found = list(client.get(search, {'q': query}).context['students'])
            self.assertIn(self.student, found)
            self.assertNotIn(self.classmate, found)

    def test_reset_sets_a_temporary_password_and_is_logged(self):
        old_hash = self.student.user.password
        student_session = self.login(self.student.user)
        response = self.login(self.ict).post(self.url, follow=True)
        self.student.user.refresh_from_db()
        self.assertNotEqual(self.student.user.password, old_hash)
        self.assertTrue(self.student.user.must_change_password)
        message = str(list(response.context['messages'])[0])
        password = message.split('Temporary password: ')[1].split()[0]
        self.assertTrue(self.student.user.check_password(password))
        entry = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_RESET)
        self.assertEqual(entry.actor, self.ict)
        self.assertNotIn(password, entry.description)
        # the student's old session is signed out
        self.assertEqual(student_session.get(reverse('dashboard:student')).status_code, 302)

    def test_everyone_else_is_refused(self):
        for user in (self.student.user, self.lecturer_user, self.hod_user, self.registrar, self.bursar):
            self.assertEqual(self.login(user).post(self.url).status_code, 403, user.username)
            self.assertEqual(
                self.login(user).get(reverse('accounts:student_password_reset')).status_code, 403,
            )
        self.assertFalse(AuditLog.objects.exists())


class ApprovalQueueTests(PortalTestBase):

    def setUp(self):
        for student in (self.student, self.classmate):
            course_services.register_course(student=student, course_offering=self.offering)

    def post(self, user, students, **filters):
        rows = [f'{s.pk}:{self.semester.pk}' for s in students]
        return self.login(user).post(reverse('courses:bulk_approve_registrations'), {'rows': rows, **filters})

    def approved(self):
        return set(RegistrationApproval.objects.filter(status='approved').values_list('student_id', flat=True))

    def test_search_and_filters(self):
        client = self.login(self.hod_user)
        url = reverse('courses:registration_approvals')

        def shown(**query):
            return {row['student'].pk for row in client.get(url, query).context['rows']}

        self.assertEqual(shown(q='test s1'), {self.student.pk})
        self.assertEqual(shown(q=self.classmate.matric_number), {self.classmate.pk})
        both = {self.student.pk, self.classmate.pk}
        self.assertEqual(shown(level='100', programme=str(self.programme.pk), semester_name='first'), both)
        self.assertEqual(shown(session=str(self.session.pk), student_department=str(self.dept.pk)), both)
        self.assertEqual(shown(level='200'), set())
        self.assertEqual(shown(status='approved'), set())

    def test_bulk_approval_ignores_rows_outside_the_filters(self):
        self.post(self.hod_user, [self.student, self.classmate], q='test s1')
        self.assertEqual(self.approved(), {self.student.pk})

    def test_bulk_approval_of_several_and_repeat_is_harmless(self):
        self.post(self.hod_user, [self.student, self.classmate])
        self.post(self.hod_user, [self.student, self.classmate])
        self.assertEqual(self.approved(), {self.student.pk, self.classmate.pk})
        self.assertEqual(RegistrationApproval.objects.count(), 2)

    def test_lecturer_and_student_cannot_bulk_approve(self):
        for user in (self.lecturer_user, self.student.user):
            self.assertEqual(self.post(user, [self.student]).status_code, 403)
        self.assertEqual(self.approved(), set())


class CalendarActivityTests(PortalTestBase):

    def data(self, **extra):
        data = {
            'session': str(self.session.pk), 'semester_name': '', 'title': 'Lectures',
            'start_date': '2099-01-05', 'end_date': '2099-02-27', 'programme': '', 'department': '',
            'level': '', 'description': '',
        }
        data.update(extra)
        return data

    def add(self, **extra):
        return self.login(self.registrar).post(reverse('academics:activity_create'), self.data(**extra))

    def test_create_edit_delete(self):
        self.add()
        activity = CalendarActivity.objects.get()
        client = self.login(self.registrar)
        client.post(reverse('academics:activity_update', args=[activity.pk]), self.data(title='Teaching'))
        activity.refresh_from_db()
        self.assertEqual(activity.title, 'Teaching')
        client.post(reverse('academics:activity_delete', args=[activity.pk]))
        self.assertFalse(CalendarActivity.objects.exists())
        self.assertTrue(CalendarActivity.all_objects.exists())

    def test_duplicates_are_refused_but_a_holiday_may_overlap(self):
        self.add()
        self.assertContains(self.add(title='lectures', start_date='2099-02-01'), 'already on this calendar')
        self.add(title='Mid-semester holiday', start_date='2099-02-12', end_date='2099-02-12')
        self.add(level='200')  # same activity, different audience
        self.assertEqual(CalendarActivity.objects.count(), 3)

    def test_students_see_only_their_own_calendar(self):
        self.add(title='For everyone')
        self.add(title='For my level', level='100', programme=str(self.programme.pk))
        self.add(title='For level two', level='200')
        self.add(title='For pharmacy', department=str(self.other_dept.pk))
        client = self.login(self.student.user)
        for view in ('list', 'calendar'):
            response = client.get(reverse('academics:calendar'), {'view': view})
            self.assertEqual(
                sorted(a.title for a in response.context['activities']), ['For everyone', 'For my level'],
            )
        self.assertContains(response, 'January 2099')

    def test_only_academic_managers_can_change_it(self):
        url = reverse('academics:activity_create')
        for user in (self.student.user, self.lecturer_user, self.hod_user):
            self.assertEqual(self.login(user).post(url, self.data()).status_code, 403)
        self.assertFalse(CalendarActivity.objects.exists())


class SharedClassTests(PortalTestBase):
    """A General Studies course offered once per programme's semester."""

    def setUp(self):
        self.gns = Department.objects.create(name='General Studies Test', code='GNX', is_general_studies=True)
        self.gst = Course.objects.create(
            code='GNX101', title='Use of English', credit_units=2, level=Level.LEVEL_100,
            department=self.gns, semester_name=SemesterName.FIRST,
        )
        second_semester = Semester.objects.create(
            session=self.session, name=SemesterName.FIRST, programme=self.programme,
            registration_start=self.semester.registration_start, registration_end=self.semester.registration_end,
        )
        LevelSemesterState.objects.create(level=Level.LEVEL_100, programme=self.programme, semester=second_semester)
        self.nursing = CourseOffering.objects.create(
            course=self.gst, semester=second_semester, lecturer=self.lecturer, capacity=50,
        )
        self.general = CourseOffering.objects.create(
            course=self.gst, semester=self.semester, lecturer=self.lecturer, capacity=50,
        )
        course_services.register_course(student=self.student, course_offering=self.nursing)
        course_services.register_course(student=self.outsider, course_offering=self.general)

    def mark(self, user=None, offering=None, **extra):
        data = {
            'date': timezone.localdate().isoformat(), 'period': '1',
            f'status-{self.student.pk}': 'present', f'status-{self.outsider.pk}': 'absent',
            f'status-{self.classmate.pk}': 'present',  # not registered: ignored
        }
        data.update(extra)
        url = reverse('attendance:mark', args=[(offering or self.nursing).pk])
        return self.login(user or self.lecturer_user).post(url, data)

    def test_class_list_combines_every_programme(self):
        client = self.login(self.lecturer_user)
        url = reverse('results:class_list', args=[self.nursing.pk])
        response = client.get(url)
        self.assertEqual({r.student for r in response.context['registrations']}, {self.student, self.outsider})
        filtered = client.get(url, {'department': str(self.other_dept.pk)}).context['registrations']
        self.assertEqual([r.student for r in filtered], [self.outsider])
        export = client.get(reverse('results:class_list_export', args=[self.general.pk])).content.decode()
        self.assertIn(self.student.matric_number, export)
        self.assertIn(self.outsider.matric_number, export)

    def test_attendance_is_filed_per_offering_without_duplicates(self):
        groups = self.login(self.lecturer_user).get(reverse('attendance:class_list')).context['groups']
        self.assertEqual([(g['offering'].course, g['student_count']) for g in groups], [(self.gst, 2)])
        self.mark()
        self.mark(offering=self.general, **{f'status-{self.outsider.pk}': 'late'})
        self.assertEqual(AttendanceRecord.objects.count(), 2)
        self.assertEqual(AttendanceSession.objects.count(), 2)
        record = AttendanceRecord.objects.get(student=self.outsider)
        self.assertEqual((record.status, record.session.course_offering), ('late', self.general))

        rows = self.login(self.lecturer_user).get(
            reverse('attendance:report', args=[self.nursing.pk]),
        ).context['rows']
        self.assertEqual({r['student']: r['percentage'] for r in rows}, {self.student: 100, self.outsider: 100})
        export = self.login(self.lecturer_user).get(reverse('attendance:export', args=[self.nursing.pk]))
        self.assertIn(self.student.matric_number, export.content.decode())

    def test_future_dates_are_refused(self):
        self.mark(date=(timezone.localdate() + datetime.timedelta(days=1)).isoformat())
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_only_the_allocated_lecturer_gets_in(self):
        from apps.lecturers.models import Lecturer
        other = User.objects.create_user(username='other.lect', password='x', role=Role.LECTURER)
        Lecturer.objects.create(user=other, department=self.gns)
        self.assertEqual(self.mark(user=other).status_code, 404)
        self.assertEqual(
            self.login(other).get(reverse('results:class_list', args=[self.nursing.pk])).status_code, 404,
        )
        self.assertEqual(self.mark(user=self.student.user).status_code, 403)
        self.assertFalse(AttendanceRecord.objects.exists())

    def ebook(self, **extra):
        document = Document(
            department=self.gns, course=self.gst, title='English Reader', description='Grammar and usage',
            audience=Document.Audience.STUDENTS, uploaded_by=self.lecturer_user,
        )
        for key, value in extra.items():
            setattr(document, key, value)
        document.file.save('reader.pdf', ContentFile(real_pdf()), save=True)
        return document

    def test_registered_students_of_any_department_get_gns_ebooks(self):
        document = self.ebook()
        for student in (self.student, self.outsider):
            client = self.login(student.user)
            self.assertContains(client.get(reverse('dashboard:student')), 'English Reader')
            self.assertEqual(client.get(reverse('documents:view', args=[document.pk])).status_code, 200)
            download = client.get(reverse('documents:download', args=[document.pk]))
            self.assertEqual(download.status_code, 200)
            download.close()
        unregistered = self.login(self.classmate.user)
        for name in ('view', 'download'):
            url = reverse(f'documents:{name}', args=[document.pk])
            self.assertEqual(unregistered.get(url).status_code, 404)
        self.assertEqual(unregistered.get(reverse('documents:page', args=[document.pk, 1])).status_code, 404)

    def test_lecturers_read_pages_but_never_receive_the_file(self):
        document = self.ebook()
        client = self.login(self.lecturer_user)
        viewer = client.get(reverse('documents:view', args=[document.pk]))
        self.assertEqual(list(viewer.context['page_numbers']), [1, 2])
        self.assertNotContains(viewer, reverse('documents:download', args=[document.pk]))
        page = client.get(reverse('documents:page', args=[document.pk, 1]))
        self.assertEqual(page['Content-Type'], 'image/png')
        self.assertTrue(page.content.startswith(b'\x89PNG'))
        self.assertEqual(client.get(reverse('documents:page', args=[document.pk, 3])).status_code, 404)
        self.assertEqual(client.get(reverse('documents:download', args=[document.pk])).status_code, 403)
        library = client.get(reverse('documents:library'))
        self.assertContains(library, reverse('documents:view', args=[document.pk]))
        self.assertNotContains(library, reverse('documents:download', args=[document.pk]))

    def test_files_are_stored_outside_the_public_media_folder(self):
        document = self.ebook()
        self.assertTrue(os.path.exists(os.path.join(settings.PRIVATE_MEDIA_ROOT, document.file.name)))
        self.assertFalse(os.path.exists(os.path.join(settings.MEDIA_ROOT, document.file.name)))

    def test_old_files_keep_working_and_can_be_moved(self):
        name = f'documents/{self.gns.pk}/old.pdf'
        legacy = os.path.join(settings.MEDIA_ROOT, name)
        os.makedirs(os.path.dirname(legacy), exist_ok=True)
        with open(legacy, 'wb') as handle:
            handle.write(real_pdf())
        document = Document.objects.create(department=self.gns, course=self.gst, title='Old', file=name)
        url = reverse('documents:download', args=[document.pk])
        client = self.login(self.student.user)

        def read():
            response = client.get(url)
            body = b''.join(response.streaming_content)
            response.close()
            return body

        original = read()
        call_command('secure_documents', verbosity=0, stdout=BytesIO() and None)
        self.assertTrue(os.path.exists(legacy))  # dry run moves nothing
        call_command('secure_documents', apply=True, stdout=open(os.devnull, 'w'))
        self.assertFalse(os.path.exists(legacy))
        self.assertEqual(read(), original)
        document.refresh_from_db()
        self.assertEqual(document.file.name, name)

    def test_search_is_limited_to_what_the_user_may_see(self):
        self.ebook()
        self.ebook(course=None, department=self.other_dept, title='Secret Pharmacy Notes')
        client = self.login(self.student.user)

        def titles(**query):
            return [d.title for d in client.get(reverse('documents:library'), query).context['documents']]

        for query in ({'q': 'GNX101'}, {'q': 'use english'}, {'q': 'grammar'}, {'course': str(self.gst.pk)},
                      {'department': str(self.gns.pk)}, {}):
            self.assertEqual(titles(**query), ['English Reader'], query)
        self.assertEqual(titles(q='pharmacy'), [])

    def test_lecturer_can_file_an_upload_under_their_course_only(self):
        client = self.login(self.lecturer_user)

        def upload(course):
            return client.post(reverse('documents:library'), {
                'title': 'Notes', 'audience': 'students', 'course': str(course.pk),
                'file': SimpleUploadedFile('n.pdf', real_pdf(), content_type='application/pdf'),
            })

        foreign = Course.objects.create(
            code='PHA900', title='Not taught', credit_units=2, level=Level.LEVEL_100,
            department=self.other_dept, semester_name=SemesterName.FIRST,
        )
        upload(foreign)
        self.assertFalse(Document.objects.exists())
        upload(self.gst)
        self.assertEqual(Document.objects.get().department, self.gns)
