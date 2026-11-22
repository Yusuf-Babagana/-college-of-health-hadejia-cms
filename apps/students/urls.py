from django.urls import path

from . import views

app_name = 'students'

urlpatterns = [
    path('', views.StudentListView.as_view(), name='student_list'),
    path('add/', views.StudentCreateView.as_view(), name='student_create'),
    path('my-profile/', views.MyStudentProfileView.as_view(), name='my_profile'),
    path('my-id-card/', views.MyIDCardView.as_view(), name='id_card'),
    path('my-profile/print/', views.MyProfilePrintView.as_view(), name='my_profile_print'),
    path('<uuid:pk>/id-card/', views.StudentIDCardView.as_view(), name='student_id_card'),
    path('<uuid:pk>/profile/print/', views.StudentProfilePrintView.as_view(), name='student_profile_print'),
    path('promote/', views.StudentBulkPromoteView.as_view(), name='bulk_promote'),
    path('<uuid:pk>/edit/', views.StudentProfileUpdateView.as_view(), name='student_update'),
    path('<uuid:pk>/status/', views.StudentStatusUpdateView.as_view(), name='student_status_update'),
    path('<uuid:pk>/promote/', views.StudentPromoteView.as_view(), name='student_promote'),
    path('<uuid:pk>/archive-toggle/', views.StudentArchiveToggleView.as_view(), name='student_archive_toggle'),

    path('department/', views.DepartmentStudentListView.as_view(), name='department_student_list'),
]
