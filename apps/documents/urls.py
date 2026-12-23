from django.urls import path

from . import views

app_name = 'documents'

urlpatterns = [
    path('', views.DocumentLibraryView.as_view(), name='library'),
    path('<uuid:pk>/view/', views.DocumentViewerView.as_view(), name='view'),
    path('<uuid:pk>/page/<int:number>/', views.DocumentPageView.as_view(), name='page'),
    path('<uuid:pk>/download/', views.DocumentDownloadView.as_view(), name='download'),
    path('<uuid:pk>/delete/', views.DocumentDeleteView.as_view(), name='delete'),
]
