from django.urls import path

from . import views

app_name = 'attendance'

urlpatterns = [
    path('', views.AttendanceClassListView.as_view(), name='class_list'),
    path('<uuid:pk>/', views.MarkAttendanceView.as_view(), name='mark'),
    path('<uuid:pk>/report/', views.AttendanceReportView.as_view(), name='report'),
    path('<uuid:pk>/report/export/', views.AttendanceExportView.as_view(), name='export'),
]
