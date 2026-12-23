from django.contrib import admin

from .models import AuditLog


class SoftDeleteAdminMixin:
    """Mix into a ModelAdmin for any model based on SoftDeleteModel/BaseModel
    to get an is_deleted filter plus bulk archive/restore actions, and to
    make sure archived rows are visible in the admin (which otherwise only
    ever sees the default, non-deleted manager).
    """

    list_filter = ('is_deleted',)
    actions = ('archive_selected', 'restore_selected')

    def get_queryset(self, request):
        qs = self.model.all_objects.all()
        ordering = self.get_ordering(request)
        if ordering:
            qs = qs.order_by(*ordering)
        return qs

    @admin.action(description='Archive selected (soft delete)')
    def archive_selected(self, request, queryset):
        for obj in queryset:
            obj.delete()

    @admin.action(description='Restore selected')
    def restore_selected(self, request, queryset):
        for obj in queryset:
            obj.restore()


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'action', 'description', 'ip_address')
    list_filter = ('action',)
    search_fields = ('description', 'actor__username')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
