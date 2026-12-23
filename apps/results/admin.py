from django.contrib import admin

from apps.core.admin import SoftDeleteAdminMixin

from .models import Grade, GradeBand, ScoreSheetReview


@admin.register(GradeBand)
class GradeBandAdmin(SoftDeleteAdminMixin, admin.ModelAdmin):
    list_display = ('letter', 'min_score', 'max_score', 'grade_point', 'department', 'programme', 'is_deleted')
    list_filter = SoftDeleteAdminMixin.list_filter + ('department',)
    autocomplete_fields = ('department', 'programme')
    ordering = ('-min_score',)


@admin.register(Grade)
class GradeAdmin(SoftDeleteAdminMixin, admin.ModelAdmin):
    list_display = (
        'student', 'course_offering', 'ca_score', 'exam_score', 'total_score',
        'letter_grade', 'status', 'is_deleted',
    )
    list_filter = SoftDeleteAdminMixin.list_filter + ('status', 'course_offering__semester')
    search_fields = ('student__matric_number', 'course_offering__course__code')
    autocomplete_fields = ('student', 'course_offering', 'reviewed_by')
    ordering = ('-created_at',)
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(ScoreSheetReview)
class ScoreSheetReviewAdmin(admin.ModelAdmin):
    """Read-only: the decision history must not be edited after the fact."""

    list_display = ('course_offering', 'decision', 'reviewed_by', 'student_count', 'created_at')
    list_filter = ('decision',)
    search_fields = ('course_offering__course__code',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
