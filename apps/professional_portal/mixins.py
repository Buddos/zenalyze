from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied


PROFESSIONAL_ROLES = {
    'university_counsellor',
    'independent_therapist',
    'platform_verified_professional',
    'institution_administrator',
}


class ProfessionalRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        user = self.request.user
        therapist = getattr(user, 'therapist_profile', None)
        if getattr(user, 'is_admin_user', False):
            return True
        if not therapist or not therapist.is_active:
            return False
        professional_type = getattr(therapist, 'professional_type', '')
        return professional_type in PROFESSIONAL_ROLES or user.role == 'therapist'

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        raise PermissionDenied('Professional Therapist Portal access required.')


class ClientRelationshipRequiredMixin(ProfessionalRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        client_id = kwargs.get('client_id')
        if client_id:
            therapist = getattr(request.user, 'therapist_profile', None)
            if therapist and not therapist.sessions.filter(user_id=client_id).exists():
                raise PermissionDenied('No authorized client relationship exists.')
        return super().dispatch(request, *args, **kwargs)
