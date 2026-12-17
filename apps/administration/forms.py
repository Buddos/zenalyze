from django import forms

from .models import CrisisResource, TeamMember


class CrisisResourceForm(forms.ModelForm):
    priority = forms.IntegerField(min_value=0)
    website = forms.URLField(required=False, max_length=255)

    class Meta:
        model = CrisisResource
        fields = (
            'resource_name',
            'phone_number',
            'sms_number',
            'website',
            'description',
            'category',
            'hours',
            'priority',
            'is_active',
        )
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
        }


class TeamMemberForm(forms.ModelForm):
    status = forms.ChoiceField(choices=(('active', 'Active'), ('inactive', 'Inactive')))
    display_order = forms.IntegerField(min_value=0)
    linkedin = forms.URLField(required=False, max_length=500)
    twitter = forms.URLField(required=False, max_length=500)
    github = forms.URLField(required=False, max_length=500)

    class Meta:
        model = TeamMember
        fields = (
            'full_name',
            'role',
            'bio',
            'photo',
            'initials',
            'linkedin',
            'twitter',
            'github',
            'display_order',
            'status',
        )
        widgets = {
            'bio': forms.Textarea(attrs={'rows': 3}),
        }
