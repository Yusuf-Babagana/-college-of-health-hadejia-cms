from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import TemplateView

from apps.core.constants import Role
from apps.core.mixins import RoleRequiredMixin

from . import selectors
from .forms import DocumentUploadForm
from .models import Document

UPLOAD_ROLES = (Role.HOD, Role.LECTURER)


class DocumentLibraryView(RoleRequiredMixin, TemplateView):
    """Upload (HOD/lecturer) and download (students, lecturers) PDFs
    shared inside a department."""
    allowed_roles = (Role.STUDENT, Role.LECTURER, Role.HOD)
    template_name = 'documents/library.html'

    def _lecturer(self):
        return getattr(self.request.user, 'lecturer_profile', None)

    def get_context_data(self, form=None, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['documents'] = selectors.get_documents_for_user(user)
        context['can_upload'] = user.role in UPLOAD_ROLES and self._lecturer() is not None
        if context['can_upload']:
            context['form'] = form or DocumentUploadForm()
        context['is_hod'] = user.role == Role.HOD
        return context

    def post(self, request, *args, **kwargs):
        lecturer = self._lecturer()
        if request.user.role not in UPLOAD_ROLES or lecturer is None:
            raise Http404
        form = DocumentUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            messages.error(request, 'Please correct the highlighted fields.')
            return self.render_to_response(self.get_context_data(form=form))
        document = form.save(commit=False)
        document.department = lecturer.department
        document.uploaded_by = request.user
        document.save()
        messages.success(request, f'"{document.title}" uploaded.')
        return redirect('documents:library')


class DocumentDownloadView(RoleRequiredMixin, View):
    allowed_roles = (Role.STUDENT, Role.LECTURER, Role.HOD)

    def get(self, request, pk):
        document = get_object_or_404(selectors.get_documents_for_user(request.user), pk=pk)
        try:
            handle = document.file.open('rb')
        except (FileNotFoundError, ValueError):
            raise Http404('The file is no longer available.')
        return FileResponse(handle, as_attachment=True, filename=document.filename)


class DocumentDeleteView(RoleRequiredMixin, View):
    allowed_roles = (Role.LECTURER, Role.HOD)

    def post(self, request, pk):
        document = get_object_or_404(Document, pk=pk)
        lecturer = getattr(request.user, 'lecturer_profile', None)
        is_own = document.uploaded_by_id == request.user.pk
        is_dept_hod = bool(
            request.user.role == Role.HOD and lecturer and lecturer.department_id == document.department_id
        )
        if not (is_own or is_dept_hod):
            raise Http404
        title = document.title
        document.delete()
        messages.success(request, f'"{title}" removed.')
        return redirect('documents:library')
