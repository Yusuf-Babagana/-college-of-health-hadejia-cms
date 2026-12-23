from django.urls import path

from . import views

app_name = 'courses'

urlpatterns = [
    path('', views.CourseListView.as_view(), name='course_list'),
    path('create/', views.CourseCreateView.as_view(), name='course_create'),
    path('<uuid:pk>/edit/', views.CourseUpdateView.as_view(), name='course_update'),
    path('<uuid:pk>/archive-toggle/', views.CourseArchiveToggleView.as_view(), name='course_archive_toggle'),

    path('allocate/', views.CourseAllocationView.as_view(), name='course_allocation'),
    path('allocate/print/', views.CourseAllocationPrintView.as_view(), name='course_allocation_print'),
    path('offerings/', views.CourseOfferingListView.as_view(), name='course_offering_list'),
    path('offerings/create/', views.CourseOfferingCreateView.as_view(), name='course_offering_create'),
    path('offerings/<uuid:pk>/edit/', views.CourseOfferingUpdateView.as_view(), name='course_offering_update'),
    path(
        'offerings/<uuid:pk>/archive-toggle/',
        views.CourseOfferingArchiveToggleView.as_view(),
        name='course_offering_archive_toggle',
    ),

    path('registrations/', views.DepartmentRegistrationListView.as_view(), name='department_registrations'),
    path('registrations/<uuid:pk>/cancel/', views.HODCancelRegistrationView.as_view(), name='cancel_registration'),
    path('registrations/conflicts/', views.RegistrationConflictsView.as_view(), name='registration_conflicts'),

    path('registrations/approvals/', views.RegistrationApprovalQueueView.as_view(), name='registration_approvals'),
    path(
        'registrations/approvals/bulk/', views.BulkApproveRegistrationView.as_view(),
        name='bulk_approve_registrations',
    ),
    path(
        'registrations/approvals/<uuid:student_pk>/<uuid:semester_pk>/approve/',
        views.ApproveRegistrationView.as_view(), name='approve_registration',
    ),
    path(
        'registrations/approvals/<uuid:student_pk>/<uuid:semester_pk>/unapprove/',
        views.UnapproveRegistrationView.as_view(), name='unapprove_registration',
    ),
    path(
        'registrations/approvals/<uuid:student_pk>/<uuid:semester_pk>/manage/',
        views.ManageStudentRegistrationView.as_view(), name='manage_student_registration',
    ),
    path(
        'registrations/approvals/<uuid:student_pk>/add/',
        views.HODAddCourseView.as_view(), name='hod_add_course',
    ),

    path('available/', views.AvailableCourseListView.as_view(), name='available_courses'),
    path('available/<uuid:pk>/register/', views.RegisterCourseView.as_view(), name='register_course'),
    path('my-registrations/', views.MyCourseRegistrationsView.as_view(), name='my_registrations'),
    path('my-registrations/<uuid:pk>/drop/', views.DropCourseView.as_view(), name='drop_course'),
    path('my-registrations/slip/', views.RegistrationSlipPDFView.as_view(), name='registration_slip'),
    path('my-registrations/exam-card/', views.ExamCardView.as_view(), name='exam_card'),
    path('exam-cards/', views.ExamCardBulkView.as_view(), name='exam_cards'),
    path('exam-cards/print/', views.ExamCardPrintView.as_view(), name='exam_cards_print'),
    path('exam-cards/<uuid:pk>/preview/', views.ExamCardPreviewView.as_view(), name='exam_card_preview'),
    path('my-carryover/', views.MyCarryoverView.as_view(), name='my_carryover'),
]
