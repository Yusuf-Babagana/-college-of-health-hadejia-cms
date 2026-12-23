from django.contrib import admin

from . import permissions
from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('title', 'department', 'course', 'audience', 'uploaded_by', 'created_at')
    list_filter = ('department', 'audience')
    search_fields = ('title', 'course__code')
    autocomplete_fields = ('course',)

    def has_delete_permission(self, request, obj=None):
        return permissions.can_delete(request.user)

    def delete_model(self, request, obj):
        from .views import delete_with_audit

        delete_with_audit(request, obj)

    def delete_queryset(self, request, queryset):
        # One at a time, so each file is removed and each deletion logged.
        for document in queryset:
            self.delete_model(request, document)
