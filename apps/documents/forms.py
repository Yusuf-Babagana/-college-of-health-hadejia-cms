from django import forms

from .models import Document


class DocumentUploadForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ('title', 'description', 'audience', 'file')
        widgets = {'file': forms.ClearableFileInput(attrs={'accept': 'application/pdf,.pdf'})}
