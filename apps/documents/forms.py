from django import forms
from django.db.models import Q

from apps.core.constants import Role

from .models import Document


class DocumentUploadForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ('title', 'description', 'course', 'audience', 'file')
        widgets = {'file': forms.ClearableFileInput(attrs={'accept': 'application/pdf,.pdf'})}
        labels = {'course': 'Course (optional)'}

    def __init__(self, *args, user=None, **kwargs):
        """``course`` offers only what this uploader is authorised for: the
        courses they teach, plus their department's courses for an HOD."""
        from apps.courses.models import Course, CourseOffering

        super().__init__(*args, **kwargs)
        lecturer = getattr(user, 'lecturer_profile', None)
        courses = Course.objects.none()
        if lecturer:
            allowed = Q(pk__in=CourseOffering.objects.filter(lecturer=lecturer).values('course_id'))
            if user.role == Role.HOD:
                allowed |= Q(department_id=lecturer.department_id)
            courses = Course.objects.filter(allowed).order_by('code')
        self.fields['course'].queryset = courses
        self.fields['course'].empty_label = 'No particular course (whole department)'
        self.fields['course'].help_text = 'Students registered for the course can open it, whatever their department.'
