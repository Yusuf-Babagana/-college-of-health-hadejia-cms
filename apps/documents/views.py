from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import TemplateView

from apps.core import audit
from apps.core.constants import Role
from apps.core.mixins import RoleRequiredMixin
from apps.core.models import AuditLog

from . import permissions, rendering, selectors
from .forms import DocumentUploadForm
from .models import Document

UPLOAD_ROLES = (Role.HOD, Role.LECTURER)
READER_ROLES = (Role.STUDENT, Role.LECTURER, Role.HOD, Role.SUPER_ADMIN)
PAGE_SIZE = 20


def _uuid_or_none(raw):
    import uuid

    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        return None


class DocumentLibraryView(RoleRequiredMixin, TemplateView):
    """E-Books: upload (HOD/lecturer), search, open, and - where permitted -
    download or delete."""
    allowed_roles = READER_ROLES
    template_name = 'documents/library.html'

    def _lecturer(self):
        return getattr(self.request.user, 'lecturer_profile', None)

    def get_context_data(self, form=None, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        visible = selectors.get_documents_for_user(user)

        data = self.request.GET
        filters = {key: data.get(key, '').strip() for key in ('q', 'course', 'department', 'programme')}
        documents = selectors.search_documents(
            visible, query=filters['q'], course=_uuid_or_none(filters['course']),
            department=_uuid_or_none(filters['department']), programme=_uuid_or_none(filters['programme']),
        )
        page = Paginator(documents, PAGE_SIZE).get_page(data.get('page'))

        def options(rows):
            return sorted({(str(pk), label) for pk, label in rows if pk}, key=lambda o: o[1])

        context.update({
            'page_obj': page,
            'paginator': page.paginator,
            'is_paginated': page.has_other_pages(),
            'documents': page.object_list,
            'filters': filters,
            'is_filtered': any(filters.values()),
            'course_options': options(visible.order_by().values_list('course_id', 'course__code')),
            'department_options': options(visible.order_by().values_list('department_id', 'department__name')),
            'programme_options': options(
                visible.order_by().values_list('course__programme_id', 'course__programme__name'),
            ),
            'can_upload': user.role in UPLOAD_ROLES and self._lecturer() is not None,
            'can_download': permissions.can_download(user),
            'can_delete': permissions.can_delete(user),
        })
        if context['can_upload']:
            context['form'] = form or DocumentUploadForm(user=user)
        return context

    def post(self, request, *args, **kwargs):
        lecturer = self._lecturer()
        if request.user.role not in UPLOAD_ROLES or lecturer is None:
            raise Http404
        form = DocumentUploadForm(request.POST, request.FILES, user=request.user)
        if not form.is_valid():
            messages.error(request, 'Please correct the highlighted fields.')
            return self.render_to_response(self.get_context_data(form=form))
        document = form.save(commit=False)
        document.department = document.course.department if document.course else lecturer.department
        document.uploaded_by = request.user
        document.save()
        messages.success(request, f'"{document.title}" uploaded.')
        return redirect('documents:library')


class _DocumentAccessMixin(RoleRequiredMixin):
    allowed_roles = READER_ROLES

    def get_document(self, pk):
        return get_object_or_404(selectors.get_documents_for_user(self.request.user), pk=pk)


class DocumentViewerView(_DocumentAccessMixin, TemplateView):
    """Read a document inside the application, one page image at a time."""
    template_name = 'documents/viewer.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        document = self.get_document(kwargs['pk'])
        try:
            pages = rendering.page_count(document.file)
        except rendering.UnreadableDocument:
            pages = 0
        context.update({
            'document': document,
            'page_numbers': range(1, pages + 1),
            'can_download': permissions.can_download(self.request.user),
        })
        return context


class DocumentPageView(_DocumentAccessMixin, View):
    def get(self, request, pk, number):
        document = self.get_document(pk)
        try:
            image = rendering.render_page(document.file, number)
        except (rendering.UnreadableDocument, IndexError):
            raise Http404('That page is not available.')
        response = HttpResponse(image, content_type='image/png')
        response['Cache-Control'] = 'private, max-age=300'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class DocumentDownloadView(_DocumentAccessMixin, View):
    def get(self, request, pk):
        if not permissions.can_download(request.user):
            raise PermissionDenied('Lecturers can read e-books in the application but not download them.')
        document = self.get_document(pk)
        try:
            handle = document.file.open('rb')
        except (FileNotFoundError, ValueError):
            raise Http404('The file is no longer available.')
        return FileResponse(handle, as_attachment=True, filename=document.filename)


class DocumentDeleteView(RoleRequiredMixin, View):
    allowed_roles = (Role.SUPER_ADMIN,)

    def post(self, request, pk):
        document = get_object_or_404(Document, pk=pk)
        title = document.title
        delete_with_audit(request, document)
        messages.success(request, f'"{title}" removed.')
        return redirect('documents:library')


def delete_with_audit(request, document):
    with transaction.atomic():
        audit.record(
            request, AuditLog.Action.DOCUMENT_DELETED, document,
            f'Deleted "{document.title}" ({document.filename}), {document.department.code}',
        )
        document.delete()
