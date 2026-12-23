"""
Tests for the portal enhancements: ID card, examination card (locked behind
the exam fee), department documents, academic calendar countdown, printable
profile / course allocation / staff receipts, and the Academic Affairs role.
"""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from apps.academics import selectors as academic_selectors
from apps.academics.models import AcademicSession, LevelSemesterState, Semester
from apps.admissions.models import Programme
from apps.core.constants import Level, Role, SemesterName
from apps.core.models import AuditLog
from apps.courses import services as course_services
from apps.courses.models import Course, CourseOffering, RegistrationApproval
from apps.departments.models import Department
from apps.documents.models import Document
from apps.finance import services as finance_services
from apps.finance.models import FeeStructure, FeeType, Payment
from apps.lecturers.models import Lecturer
from apps.students.models import Guardian
from apps.students.services import create_student, update_profile_photo

User = get_user_model()
MEDIA = tempfile.mkdtemp()
PRIVATE_MEDIA = tempfile.mkdtemp()


def pdf_text(response):
    return '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)


def png_upload():
    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', (200, 260), (30, 80, 160)).save(buffer, 'PNG')
    return SimpleUploadedFile('me.png', buffer.getvalue(), content_type='image/png')


@override_settings(MEDIA_ROOT=MEDIA, PRIVATE_MEDIA_ROOT=PRIVATE_MEDIA)
class PortalTestBase(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)
        shutil.rmtree(PRIVATE_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.session = AcademicSession.objects.create(name='2098/2099')
        now = timezone.now()
        cls.semester = Semester.objects.create(
            session=cls.session, name=SemesterName.FIRST,
            registration_start=now - timedelta(days=5), registration_end=now + timedelta(days=20),
            start_date=(now - timedelta(days=3)).date(),
            exam_start_date=(now + timedelta(days=40)).date(),
            end_date=(now + timedelta(days=60)).date(),
        )
        LevelSemesterState.objects.create(level=Level.LEVEL_100, semester=cls.semester)

        cls.dept = Department.objects.create(name='Nursing Dept', code='NUR')
        cls.other_dept = Department.objects.create(name='Pharmacy Dept', code='PHA')
        cls.programme = Programme.objects.create(
            name='Nursing', short_code='NUR', department=cls.dept, duration_levels=4,
        )

        cls.student = cls.make_student('s1', cls.dept)
        cls.classmate = cls.make_student('s2', cls.dept)
        cls.outsider = cls.make_student('s3', cls.other_dept)

        cls.course = Course.objects.create(
            code='NUR101', title='Fundamentals of Nursing', credit_units=3, level=Level.LEVEL_100,
            department=cls.dept, semester_name=SemesterName.FIRST, programme=cls.programme,
        )
        cls.offering = CourseOffering.objects.create(course=cls.course, semester=cls.semester, capacity=50)

        cls.hod_user = User.objects.create_user(
            username='hod.nur', password='x', role=Role.HOD, first_name='Fatima', last_name='Sani',
            phone_number='08030000001',
        )
        cls.hod = Lecturer.objects.create(user=cls.hod_user, department=cls.dept)
        cls.lecturer_user = User.objects.create_user(
            username='lect.nur', password='x', role=Role.LECTURER, first_name='Bello', last_name='Ahmad',
            phone_number='08031112222',
        )
        cls.lecturer = Lecturer.objects.create(user=cls.lecturer_user, department=cls.dept)
        cls.affairs = User.objects.create_user(
            username='affairs', password='x', role=Role.ACADEMIC_AFFAIRS, first_name='Maryam',
        )
        cls.bursar = User.objects.create_user(username='bursar', password='x', role=Role.BURSAR)
        cls.registrar = User.objects.create_user(
            username='registrar', password='x', role=Role.REGISTRAR, first_name='Ibrahim', last_name='Musa',
        )

    @classmethod
    def make_student(cls, tag, department):
        student, _ = create_student(
            first_name='Test', last_name=tag, email=f'{tag}@example.test',
            matric_number=f'{department.code}/2098/{tag}', department=department,
            level=Level.LEVEL_100, admission_session=cls.session,
            programme=cls.programme if department.code == 'NUR' else None,
        )
        student.user.must_change_password = False
        student.user.save(update_fields=['must_change_password'])
        return student

    def login(self, user):
        client = Client()
        client.force_login(user)
        return client


class IDCardAndProfilePrintTests(PortalTestBase):

    def test_id_card_needs_a_profile_picture(self):
        response = self.login(self.student.user).get(reverse('students:id_card'))
        self.assertRedirects(response, reverse('students:my_profile'), fetch_redirect_response=False)

    def test_student_gets_a_two_sided_id_card(self):
        update_profile_photo(self.student.user, png_upload())
        response = self.login(self.student.user).get(reverse('students:id_card'))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text = pdf_text(response)
        self.assertIn('FRONT', text)
        self.assertIn('BACK', text)
        self.assertIn(self.student.matric_number, text)
        self.assertIn('Authorized Signature', text)
        self.assertIn('Ibrahim Musa', text)  # the Registrar's name under the signature line

    def test_registrar_can_print_any_students_card_but_a_lecturer_cannot(self):
        url = reverse('students:student_id_card', args=[self.student.pk])
        self.assertEqual(self.login(self.registrar).get(url)['Content-Type'], 'application/pdf')
        self.assertEqual(self.login(self.lecturer_user).get(url).status_code, 403)

    def test_student_can_print_their_profile_with_guardian(self):
        Guardian.objects.create(
            student=self.student, full_name='Musa Kabir', relationship=Guardian.Relationship.HUSBAND,
            phone_number='08011112222', address='Hadejia',
        )
        response = self.login(self.student.user).get(reverse('students:my_profile_print'))
        text = pdf_text(response)
        self.assertIn('STUDENT PROFILE', text)
        self.assertIn('Musa Kabir', text)
        self.assertIn('Husband', text)

    def test_saved_profile_page_offers_printing(self):
        response = self.login(self.student.user).get(reverse('students:my_profile'), {'saved': '1'})
        self.assertContains(response, reverse('students:my_profile_print'))

    def test_guardian_relationship_accepts_husband(self):
        self.assertIn('husband', dict(Guardian.Relationship.choices))


class ExamCardTests(PortalTestBase):

    def setUp(self):
        self.exam_fee = FeeType.objects.create(name='Board Exam Fee', is_exam_fee=True)
        self.fee = FeeStructure.objects.create(
            fee_type=self.exam_fee, department=self.dept, programme=self.programme, level=Level.LEVEL_100,
            session=self.session, semester=self.semester, amount=Decimal('10000.00'),
        )
        self.invoice = finance_services.generate_invoice(student=self.student, fee_structure=self.fee)
        course_services.register_course(student=self.student, course_offering=self.offering)
        self.client_ = self.login(self.student.user)

    def approve(self):
        RegistrationApproval.objects.create(
            student=self.student, semester=self.semester, status=RegistrationApproval.Status.APPROVED,
        )

    def pay(self, amount, reference):
        finance_services.record_offline_payment(
            invoice=self.invoice, amount=Decimal(amount), reference=reference, notes='', recorded_by=self.bursar,
        )

    def filters(self, **extra):
        return {
            'session': str(self.session.pk), 'semester': SemesterName.FIRST,
            'programme': str(self.programme.pk), 'level': str(Level.LEVEL_100), **extra,
        }

    def officer(self):
        user = User.objects.create_user(username='exams', password='x', role=Role.EXAM_OFFICER)
        return self.login(user)

    def roster(self, client):
        response = client.get(reverse('courses:exam_cards'), self.filters())
        return {row['student'].pk: row for row in response.context['roster']}

    def test_students_can_no_longer_print_a_card(self):
        self.approve()
        self.pay('10000.00', 'T-1')
        self.assertEqual(self.client_.get(reverse('courses:exam_card')).status_code, 403)
        for name in ('courses:exam_cards', 'courses:exam_cards_print'):
            self.assertEqual(self.client_.get(reverse(name)).status_code, 403)
        url = reverse('courses:exam_card_preview', args=[self.student.pk])
        self.assertEqual(self.client_.get(url, self.filters()).status_code, 403)

    def test_eligibility_follows_approval_then_fee(self):
        officer = self.officer()
        self.assertEqual(self.roster(officer)[self.student.pk]['reason'], 'Registration not yet approved')
        self.assertEqual(self.roster(officer)[self.classmate.pk]['reason'], 'No course registration')
        self.approve()
        self.assertEqual(self.roster(officer)[self.student.pk]['reason'], 'Examination fee not fully paid')
        self.pay('4000.00', 'T-1')
        self.assertFalse(self.roster(officer)[self.student.pk]['eligible'])
        self.pay('6000.00', 'T-2')
        self.assertTrue(self.roster(officer)[self.student.pk]['eligible'])
        self.assertNotIn(self.outsider.pk, self.roster(officer))

    def test_bulk_print_covers_only_selected_eligible_students(self):
        officer = self.officer()
        self.approve()
        self.pay('10000.00', 'T-1')
        response = officer.post(reverse('courses:exam_cards_print'), self.filters(
            students=[str(self.student.pk), str(self.classmate.pk), str(self.outsider.pk)],
        ))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(len(PdfReader(BytesIO(response.content)).pages), 1)
        text = pdf_text(response)
        self.assertIn('EXAMINATION CARD', text)
        self.assertIn(self.student.matric_number, text)
        self.assertNotIn(self.classmate.matric_number, text)
        self.assertIn('NUR101', text)
        self.assertIn('INVIGILATOR', text)

    def test_ineligible_student_cannot_be_forced_into_a_print_run(self):
        response = self.officer().post(
            reverse('courses:exam_cards_print'), self.filters(students=[str(self.student.pk)]),
        )
        self.assertEqual(response.status_code, 302)

    def test_large_print_runs_are_split_into_batches(self):
        from unittest import mock

        course_services.register_course(student=self.classmate, course_offering=self.offering)
        self.exam_fee.is_exam_fee = False
        self.exam_fee.save()
        for student in (self.student, self.classmate):
            RegistrationApproval.objects.create(
                student=student, semester=self.semester, status=RegistrationApproval.Status.APPROVED,
            )
        officer = self.officer()
        students = [str(self.student.pk), str(self.classmate.pk)]
        with mock.patch('apps.courses.views.EXAM_CARD_BATCH', 1):
            self.assertContains(officer.get(reverse('courses:exam_cards'), self.filters()), 'name="batch" value="2"')
            second = officer.post(reverse('courses:exam_cards_print'), self.filters(students=students, batch='2'))
        text = pdf_text(second)
        self.assertIn(self.classmate.matric_number, text)
        self.assertNotIn(self.student.matric_number, text)

    def test_bulk_print_puts_one_student_on_each_page(self):
        course_services.register_course(student=self.classmate, course_offering=self.offering)
        self.exam_fee.is_exam_fee = False
        self.exam_fee.save()
        for student in (self.student, self.classmate):
            RegistrationApproval.objects.create(
                student=student, semester=self.semester, status=RegistrationApproval.Status.APPROVED,
            )
        response = self.officer().post(reverse('courses:exam_cards_print'), self.filters(
            students=[str(self.student.pk), str(self.classmate.pk)],
        ))
        self.assertEqual(len(PdfReader(BytesIO(response.content)).pages), 2)


class DocumentTests(PortalTestBase):

    def upload(self, user, **extra):
        data = {
            'title': 'Timetable', 'description': '', 'audience': Document.Audience.STUDENTS,
            'file': SimpleUploadedFile('timetable.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        }
        data.update(extra)
        return self.login(user).post(reverse('documents:library'), data)

    def test_hod_uploads_and_department_students_download(self):
        self.upload(self.hod_user)
        document = Document.objects.get()
        self.assertEqual(document.department, self.dept)

        response = self.login(self.student.user).get(reverse('documents:download', args=[document.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        response.close()

    def test_students_of_other_departments_cannot_see_it(self):
        self.upload(self.hod_user)
        document = Document.objects.get()
        self.assertEqual(
            self.login(self.outsider.user).get(reverse('documents:download', args=[document.pk])).status_code, 404,
        )

    def test_lecturer_only_documents_are_hidden_from_students(self):
        self.upload(self.hod_user, audience=Document.Audience.LECTURERS)
        document = Document.objects.get()
        self.assertEqual(
            self.login(self.student.user).get(reverse('documents:download', args=[document.pk])).status_code, 404,
        )
        response = self.login(self.lecturer_user).get(reverse('documents:view', args=[document.pk]))
        self.assertEqual(response.status_code, 200)

    def test_only_pdfs_are_accepted(self):
        bad = SimpleUploadedFile('notes.exe', b'MZ', content_type='application/octet-stream')
        self.upload(self.lecturer_user, file=bad)
        self.assertEqual(Document.objects.count(), 0)

    def test_students_cannot_upload(self):
        self.assertEqual(self.upload(self.student.user).status_code, 404)
        self.assertEqual(Document.objects.count(), 0)

    def test_only_the_system_administrator_can_delete(self):
        self.upload(self.lecturer_user)
        document = Document.objects.get()
        url = reverse('documents:delete', args=[document.pk])
        for user in (self.student.user, self.lecturer_user, self.hod_user, self.registrar):
            self.assertEqual(self.login(user).post(url).status_code, 403, user.username)
        self.assertEqual(Document.objects.count(), 1)

        admin = User.objects.create_user(username='sysadmin', password='x', role=Role.SUPER_ADMIN)
        self.login(admin).post(url)
        self.assertEqual(Document.objects.count(), 0)
        entry = AuditLog.objects.get(action=AuditLog.Action.DOCUMENT_DELETED)
        self.assertEqual((entry.actor, entry.target_id), (admin, str(document.pk)))


class CalendarTests(PortalTestBase):

    def test_countdown_counts_days_to_each_milestone(self):
        today = timezone.localdate()
        countdown = academic_selectors.get_semester_countdown([self.semester], today=today)
        self.assertEqual(countdown['ending'][0]['days_left'], 60)
        self.assertEqual(countdown['next_event']['label'], 'Registration closes')
        labels = [event['label'] for event in academic_selectors.get_calendar_events([self.semester])]
        self.assertEqual(labels[-2:], ['Examinations begin', 'Semester ends'])

    def test_semester_without_dates_contributes_nothing(self):
        bare = Semester(session=self.session, name=SemesterName.SECOND)
        self.assertEqual(academic_selectors.get_calendar_events([bare]), [])

    def test_calendar_page_and_dashboard_widget_render(self):
        client = self.login(self.student.user)
        self.assertContains(client.get(reverse('academics:calendar')), 'Examinations begin')
        self.assertContains(client.get(reverse('dashboard:student')), 'Semester Countdown')

    def test_semester_end_cannot_precede_its_start(self):
        from django.core.exceptions import ValidationError

        semester = Semester(
            session=self.session, name=SemesterName.SECOND,
            start_date=timezone.localdate(), end_date=timezone.localdate() - timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            semester.clean()


class AllocationAndReceiptPrintTests(PortalTestBase):

    def test_hod_prints_allocation_with_lecturer_course_and_phone(self):
        self.offering.lecturer = self.lecturer
        self.offering.save()
        response = self.login(self.hod_user).get(reverse('courses:course_allocation_print'))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text = pdf_text(response)
        for expected in ('Bello Ahmad', '08031112222', 'NUR101', 'Fundamentals of Nursing'):
            self.assertIn(expected, text)

    def test_unallocated_courses_are_listed_separately(self):
        text = pdf_text(self.login(self.hod_user).get(reverse('courses:course_allocation_print')))
        self.assertIn('NOT YET ALLOCATED', text)

    def test_students_cannot_print_the_allocation(self):
        self.assertEqual(self.login(self.student.user).get(reverse('courses:course_allocation_print')).status_code, 403)

    def test_bursar_prints_receipt_for_an_offline_payment(self):
        fee = FeeStructure.objects.create(
            fee_type=FeeType.objects.create(name='Tuition'), department=self.dept, programme=self.programme,
            level=Level.LEVEL_100, session=self.session, semester=self.semester, amount=Decimal('5000.00'),
        )
        invoice = finance_services.generate_invoice(student=self.student, fee_structure=fee)
        payment = finance_services.record_offline_payment(
            invoice=invoice, amount=Decimal('5000.00'), reference='TELLER-9', notes='GTB', recorded_by=self.bursar,
        )
        url = reverse('finance:staff_payment_receipt', args=[payment.pk])
        response = self.login(self.bursar).get(url)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('TELLER-9', pdf_text(response))
        # the student can still open their own copy, but not the staff URL
        self.assertEqual(self.login(self.student.user).get(url).status_code, 403)
        own = self.login(self.student.user).get(reverse('finance:payment_receipt', args=[payment.pk]))
        self.assertEqual(own['Content-Type'], 'application/pdf')

    def test_pending_payment_has_no_staff_receipt(self):
        fee = FeeStructure.objects.create(
            fee_type=FeeType.objects.create(name='Hostel'), department=self.dept, programme=self.programme,
            level=Level.LEVEL_100, session=self.session, semester=self.semester, amount=Decimal('5000.00'),
        )
        invoice = finance_services.generate_invoice(student=self.student, fee_structure=fee)
        payment = Payment.objects.create(
            invoice=invoice, amount=Decimal('1.00'), method=Payment.Method.ONLINE, reference='P-1',
        )
        response = self.login(self.bursar).get(reverse('finance:staff_payment_receipt', args=[payment.pk]))
        self.assertEqual(response.status_code, 302)


class AcademicAffairsTests(PortalTestBase):

    def setUp(self):
        # A registered student in a department the Academic Affairs officer does not "belong" to.
        course_services.register_course(student=self.student, course_offering=self.offering)

    def test_role_has_its_own_dashboard(self):
        client = self.login(self.affairs)
        self.assertRedirects(client.get(reverse('dashboard:redirect')), reverse('dashboard:academic_affairs'),
                             fetch_redirect_response=False)
        response = client.get(reverse('dashboard:academic_affairs'))
        self.assertContains(response, self.student.matric_number)

    def test_approves_registrations_across_departments(self):
        client = self.login(self.affairs)
        self.assertContains(client.get(reverse('courses:registration_approvals')), self.student.matric_number)
        client.post(reverse('courses:approve_registration', args=[self.student.pk, self.semester.pk]))
        self.assertTrue(
            RegistrationApproval.objects.get(student=self.student, semester=self.semester).is_approved
        )
        self.assertEqual(
            RegistrationApproval.objects.get(student=self.student, semester=self.semester).reviewed_by, self.affairs,
        )

    def test_adds_and_drops_courses_for_a_student(self):
        second = Course.objects.create(
            code='NUR102', title='Anatomy', credit_units=2, level=Level.LEVEL_100,
            department=self.dept, semester_name=SemesterName.FIRST, programme=self.programme,
        )
        second_offering = CourseOffering.objects.create(course=second, semester=self.semester, capacity=50)
        client = self.login(self.affairs)

        client.post(reverse('courses:hod_add_course', args=[self.student.pk]), {'course_offering': second_offering.pk})
        self.assertEqual(self.student.course_registrations.filter(status='registered').count(), 2)

        registration = self.student.course_registrations.get(course_offering=self.offering)
        client.post(reverse('courses:cancel_registration', args=[registration.pk]))
        registration.refresh_from_db()
        self.assertEqual(registration.status, 'dropped')

    def test_cannot_open_other_screens(self):
        client = self.login(self.affairs)
        for name in ('courses:course_allocation', 'finance:payment_list', 'students:student_list'):
            self.assertEqual(client.get(reverse(name)).status_code, 403, name)

    def test_students_and_lecturers_cannot_use_the_dashboard(self):
        self.assertEqual(self.login(self.student.user).get(reverse('dashboard:academic_affairs')).status_code, 403)
        self.assertEqual(self.login(self.lecturer_user).get(reverse('dashboard:academic_affairs')).status_code, 403)

    def test_hod_of_another_department_still_cannot_touch_this_student(self):
        other_hod = User.objects.create_user(username='hod.pha', password='x', role=Role.HOD)
        Lecturer.objects.create(user=other_hod, department=self.other_dept)
        response = self.login(other_hod).post(
            reverse('courses:approve_registration', args=[self.student.pk, self.semester.pk]),
        )
        self.assertEqual(response.status_code, 404)


class NotificationBellTests(PortalTestBase):

    def setUp(self):
        course_services.register_course(student=self.student, course_offering=self.offering)

    def counts(self, user):
        response = self.login(user).get(reverse('dashboard:redirect'), follow=True)
        return response.context['nav_counts'], response

    def test_hod_and_academic_affairs_see_pending_registrations(self):
        for user in (self.hod_user, self.affairs):
            counts, response = self.counts(user)
            self.assertEqual(counts['registrations'], 1)
            self.assertContains(response, 'Course registrations awaiting approval')

    def test_count_drops_once_approved(self):
        RegistrationApproval.objects.create(
            student=self.student, semester=self.semester, status=RegistrationApproval.Status.APPROVED,
        )
        counts, response = self.counts(self.affairs)
        self.assertNotIn('registrations', counts)
        self.assertContains(response, 'all caught up')

    def test_hod_sees_grades_awaiting_review_only_for_their_department(self):
        from apps.results.models import Grade

        Grade.objects.create(student=self.student, course_offering=self.offering, status=Grade.Status.SUBMITTED)
        self.assertEqual(self.counts(self.hod_user)[0]['grade_review'], 1)
        other_hod = User.objects.create_user(username='hod.pha2', password='x', role=Role.HOD)
        Lecturer.objects.create(user=other_hod, department=self.other_dept)
        self.assertNotIn('grade_review', self.counts(other_hod)[0])

    def test_lecturer_sees_returned_grades(self):
        from apps.results.models import Grade

        self.offering.lecturer = self.lecturer
        self.offering.save()
        Grade.objects.create(student=self.student, course_offering=self.offering, status=Grade.Status.REJECTED)
        self.assertEqual(self.counts(self.lecturer_user)[0]['grade_returned'], 1)
