from django.contrib import admin

from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('title', 'department', 'audience', 'uploaded_by', 'created_at')
    list_filter = ('department', 'audience')
    search_fields = ('title',)
