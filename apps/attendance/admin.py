from django.contrib import admin

from .models import AttendanceRecord, AttendanceSession


class AttendanceRecordInline(admin.TabularInline):
    model = AttendanceRecord
    extra = 0
    autocomplete_fields = ('student',)


@admin.register(AttendanceSession)
class AttendanceSessionAdmin(admin.ModelAdmin):
    list_display = ('course_offering', 'date', 'period', 'marked_by')
    list_filter = ('date',)
    search_fields = ('course_offering__course__code',)
    autocomplete_fields = ('course_offering',)
    inlines = (AttendanceRecordInline,)
