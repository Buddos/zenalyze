import json
import re
import time
from io import BytesIO
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts import supabase_auth
from apps.accounts.models import UserSettings
from apps.accounts.supabase_auth import SupabaseAuthError


User = get_user_model()


class SupabaseAuthRequestTests(TestCase):
    @override_settings(
        SUPABASE_URL='https://project.supabase.co',
        SUPABASE_ANON_KEY='public-test-key',
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
    )
    @patch('apps.accounts.supabase_auth.requests.post')
    def test_signup_uses_supabase_auth_and_configured_confirmation_redirect(self, post_request):
        response = Mock(status_code=200)
        response.json.return_value = {'id': '66666666-6666-4666-8666-666666666666'}
        post_request.return_value = response

        result = supabase_auth.sign_up(
            'person@example.test',
            'safe-test-pass-123',
            {'username': 'person'},
            'https://zenalyze.example/auth/confirm',
        )

        self.assertEqual(result['id'], '66666666-6666-4666-8666-666666666666')
        post_request.assert_called_once_with(
            'https://project.supabase.co/auth/v1/signup',
            params={'redirect_to': 'https://zenalyze.example/auth/confirm'},
            json={
                'email': 'person@example.test',
                'password': 'safe-test-pass-123',
                'data': {'username': 'person'},
            },
            headers={
                'apikey': 'public-test-key',
                'Authorization': 'Bearer public-test-key',
                'Content-Type': 'application/json',
            },
            timeout=30,
        )

    @override_settings(
        SUPABASE_URL='https://project.supabase.co',
        SUPABASE_ANON_KEY='public-test-key',
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
    )
    @patch('apps.accounts.supabase_auth.requests.post')
    def test_signup_logs_transport_failure_without_exposing_credentials(
        self,
        post_request,
    ):
        post_request.side_effect = supabase_auth.requests.exceptions.InvalidHeader(
            'Invalid header includes private-test-key'
        )

        with self.assertLogs('apps.accounts.supabase_auth', level='WARNING') as logs:
            with self.assertRaises(SupabaseAuthError) as error:
                supabase_auth.sign_up(
                    'person@example.test',
                    'private-test-password',
                    {'username': 'person'},
                    'https://zenalyze.example/auth/confirm',
                )

        self.assertEqual(error.exception.code, 'service_unavailable')
        self.assertIn('InvalidHeader', logs.output[0])
        self.assertIn('path=signup', logs.output[0])
        self.assertNotIn('person@example.test', logs.output[0])
        self.assertNotIn('private-test-password', logs.output[0])
        self.assertNotIn('private-test-key', logs.output[0])
        self.assertEqual(post_request.call_args.kwargs['timeout'], 30)


class UserProfileDropdownTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='profile-dropdown-user',
            email='profile-dropdown@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_dashboard_profile_dropdown_matches_account_actions(self):
        response = self.client.get(reverse('wellness:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Personal account')
        for label in (
            'My Profile',
            'Account Settings',
            'Preferences',
            'Privacy &amp; Security',
            'Help &amp; Support',
            'Logout',
        ):
            self.assertContains(response, label)
        self.assertNotContains(response, 'Full History')

    def test_account_settings_explains_record_controls_and_deletion_requests(self):
        response = self.client.get(reverse('accounts:settings'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Generate a private wellness summary')
        self.assertContains(response, reverse('wellness:report'))
        self.assertContains(response, reverse('core:contact'))
        self.assertNotContains(response, 'permanently wipe your account')

    def test_theme_preference_api_persists_each_supported_mode(self):
        for theme in ('light', 'dark', 'auto'):
            with self.subTest(theme=theme):
                response = self.client.post(
                    reverse('accounts:update_theme'),
                    data=json.dumps({'theme': theme}),
                    content_type='application/json',
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['theme'], theme)
                self.user.settings.refresh_from_db()
                self.assertEqual(self.user.settings.theme, theme)


class LoginCSRFTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='csrf-login-user',
            email='csrf-login@example.test',
            password='safe-test-pass-123',
        )
        self.client = Client(enforce_csrf_checks=True)

    @override_settings(CSRF_TRUSTED_ORIGINS=['https://csrf-test.example.test'])
    def test_login_form_posts_its_csrf_token_and_is_not_cacheable(self):
        response = self.client.get(reverse('accounts:login'), secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('csrftoken', self.client.cookies)
        token_match = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', response.content)
        self.assertIsNotNone(token_match)

        post_response = self.client.post(reverse('accounts:login'), {
            'username': self.user.username,
            'password': 'safe-test-pass-123',
            'csrfmiddlewaretoken': token_match.group(1).decode(),
        }, secure=True, HTTP_ORIGIN='https://csrf-test.example.test')

        self.assertEqual(post_response.status_code, 302)
        self.assertEqual(post_response.url, reverse('wellness:dashboard'))
        session_key = self.client.session.session_key
        stored_session = Session.objects.get(session_key=session_key)
        self.assertEqual(stored_session.get_decoded()['_auth_user_id'], str(self.user.id))

    def test_stale_login_token_returns_a_fresh_form(self):
        response = self.client.get(reverse('accounts:login'), secure=True)
        old_cookie = self.client.cookies['csrftoken'].value

        response = self.client.post(reverse('accounts:login'), {
            'username': 'nonexistent-csrf-diagnostic-user',
            'password': 'not-a-real-password',
            'csrfmiddlewaretoken': 'invalid-stale-token',
        }, secure=True, HTTP_ORIGIN='https://zenalyze-six.vercel.app')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your security token expired. Please try again.')
        self.assertNotEqual(self.client.cookies['csrftoken'].value, old_cookie)
        self.assertIn(b'name="csrfmiddlewaretoken"', response.content)

    def test_registration_form_is_uncached_and_recovers_from_stale_token(self):
        response = self.client.get(reverse('accounts:register'), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        old_cookie = self.client.cookies['csrftoken'].value

        response = self.client.post(reverse('accounts:register'), {
            'username': 'csrf-register-test',
            'email': 'csrf-register@example.test',
            'password': 'safe-test-pass-123',
            'confirm_password': 'safe-test-pass-123',
            'csrfmiddlewaretoken': 'invalid-stale-token',
        }, secure=True, HTTP_ORIGIN='https://zenalyze-six.vercel.app')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your security token expired. Please try again.')
        self.assertNotEqual(self.client.cookies['csrftoken'].value, old_cookie)
        self.assertFalse(User.objects.filter(username='csrf-register-test').exists())


class AccountRegistrationTests(TestCase):
    def test_auth_pages_use_google_identity_services_without_firebase(self):
        for route_name, auth_label, button_text in (
            ('accounts:login', 'Sign In', 'signin_with'),
            ('accounts:register', 'Create Free Account', 'signup_with'),
        ):
            with self.subTest(page=route_name):
                with override_settings(GOOGLE_CLIENT_ID='google-client-id'):
                    response = self.client.get(reverse(route_name))

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get('Cross-Origin-Opener-Policy'), 'same-origin-allow-popups')
                self.assertContains(response, auth_label)
                self.assertNotContains(response, 'firebase')
                self.assertContains(response, 'https://accounts.google.com/gsi/client')
                self.assertContains(response, 'google-client-id')
                self.assertContains(response, button_text)
                self.assertContains(response, 'id="googleSignInProgress"')
                self.assertContains(response, 'Signing you in with Google')
                self.assertContains(response, 'Do not select Google again')

        self.assertEqual(reverse('accounts:google_auth'), '/auth/google/')
        self.assertEqual(self.client.get(reverse('accounts:google_auth')).status_code, 405)

    @override_settings(GOOGLE_CLIENT_ID='google-client-id')
    @patch('apps.accounts.views.http_requests.get')
    def test_google_id_token_creates_user_and_logs_in(self, token_request):
        token_response = Mock(status_code=200)
        token_response.json.return_value = {
            'aud': 'google-client-id',
            'iss': 'https://accounts.google.com',
            'exp': str(int(time.time()) + 3600),
            'sub': 'google-user-subject',
            'email': 'google-signup@example.test',
            'email_verified': 'true',
            'name': 'Google Signup',
            'picture': 'https://example.test/avatar.png',
        }
        token_request.return_value = token_response

        response = self.client.post(
            reverse('accounts:google_auth'),
            data='{"credential":"signed-google-id-token"}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        self.assertTrue(response.json()['created'])
        user = User.objects.get(email='google-signup@example.test')
        self.assertEqual(user.full_name, 'Google Signup')
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_active)
        self.assertTrue(user.email_verified)
        self.assertIsNone(user.supabase_auth_id)
        self.assertTrue(UserSettings.objects.filter(user=user).exists())
        self.assertEqual(str(user.pk), self.client.session['_auth_user_id'])
        self.assertEqual(token_request.call_args.kwargs['params'], {
            'id_token': 'signed-google-id-token',
        })

        existing_account_response = self.client.post(
            reverse('accounts:google_auth'),
            data='{"credential":"signed-google-id-token"}',
            content_type='application/json',
        )
        self.assertEqual(existing_account_response.status_code, 200)
        self.assertFalse(existing_account_response.json()['created'])
        self.assertEqual(str(user.pk), self.client.session['_auth_user_id'])

    @override_settings(GOOGLE_CLIENT_ID='google-client-id')
    @patch('apps.accounts.views.http_requests.get')
    def test_google_id_token_with_wrong_audience_is_rejected(self, token_request):
        token_response = Mock(status_code=200)
        token_response.json.return_value = {
            'aud': 'another-client-id',
            'iss': 'https://accounts.google.com',
            'exp': str(int(time.time()) + 3600),
            'sub': 'google-user-subject',
            'email': 'not-created@example.test',
            'email_verified': True,
        }
        token_request.return_value = token_response

        response = self.client.post(
            reverse('accounts:google_auth'),
            data='{"credential":"wrong-audience-token"}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(User.objects.filter(email='not-created@example.test').exists())

    @override_settings(GOOGLE_CLIENT_ID='google-client-id')
    @patch('apps.accounts.views.http_requests.get')
    def test_google_sign_in_does_not_bypass_email_confirmation(self, token_request):
        user = User.objects.create_user(
            username='unconfirmed-google-user',
            email='unconfirmed-google@example.test',
            password='safe-test-pass-123',
            is_active=False,
            email_verified=False,
        )
        token_response = Mock(status_code=200)
        token_response.json.return_value = {
            'aud': 'google-client-id',
            'iss': 'https://accounts.google.com',
            'exp': str(int(time.time()) + 3600),
            'sub': 'unconfirmed-google-subject',
            'email': user.email,
            'email_verified': 'true',
        }
        token_request.return_value = token_response

        response = self.client.post(
            reverse('accounts:google_auth'),
            data='{"credential":"signed-google-id-token"}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertNotIn('_auth_user_id', self.client.session)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(user.email_verified)

    @override_settings(GOOGLE_CLIENT_ID='google-client-id')
    def test_google_id_token_endpoint_requires_csrf_protection(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            reverse('accounts:google_auth'),
            data='{"credential":"signed-google-id-token"}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)

    @patch('apps.accounts.views.supabase_auth.sign_up')
    def test_successful_registration_confirms_account_creation(self, supabase_sign_up):
        auth_id = '44444444-4444-4444-8444-444444444444'
        supabase_sign_up.return_value = {
            'id': auth_id,
            'email': 'signup-confirmation@example.test',
            'identities': [{'identity_id': 'supabase-identity'}],
            'user_metadata': {'full_name': 'Signup Confirmation'},
        }

        response = self.client.post(reverse('accounts:register'), {
            'username': 'signup-confirmation-test',
            'email': 'signup-confirmation@example.test',
            'full_name': 'Signup Confirmation',
            'password': 'safe-test-pass-123',
            'confirm_password': 'safe-test-pass-123',
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'A confirmation email was sent. Check your inbox or spam folder, then '
            'confirm your email before signing in.',
        )
        self.assertNotContains(response, 'signup-confirmation@example.test')
        user = User.objects.get(username='signup-confirmation-test')
        self.assertEqual(user.email, 'signup-confirmation@example.test')
        self.assertFalse(user.has_usable_password())
        self.assertEqual(str(user.supabase_auth_id), auth_id)
        self.assertTrue(UserSettings.objects.filter(user=user).exists())
        self.assertFalse(user.is_active)
        self.assertFalse(user.email_verified)
        self.assertNotIn('_auth_user_id', self.client.session)
        dashboard_response = self.client.get(reverse('wellness:dashboard'))
        self.assertRedirects(
            dashboard_response,
            f'{reverse("accounts:login")}?next={reverse("wellness:dashboard")}',
            fetch_redirect_response=False,
        )
        supabase_sign_up.assert_called_once_with(
            'signup-confirmation@example.test',
            'safe-test-pass-123',
            {
                'full_name': 'Signup Confirmation',
                'username': 'signup-confirmation-test',
                'role': 'user',
            },
            'http://testserver/auth/confirm',
        )
        with patch(
            'apps.accounts.views.supabase_auth.sign_in_with_password',
            side_effect=SupabaseAuthError(
                'Email not confirmed',
                code='email_not_confirmed',
            ),
        ):
            unverified_login = self.client.post(reverse('accounts:login'), {
                'username': user.username,
                'password': 'safe-test-pass-123',
            })
        self.assertEqual(unverified_login.status_code, 200)
        self.assertContains(unverified_login, 'Please confirm your email address using the link sent by Supabase Auth')
        self.assertNotIn('_auth_user_id', self.client.session)

        with patch(
            'apps.accounts.views.supabase_auth.verify_otp',
            return_value={
                'user': {
                    'id': auth_id,
                    'email': user.email,
                    'email_confirmed_at': '2026-01-01T00:00:00Z',
                    'user_metadata': {'full_name': 'Signup Confirmation'},
                },
                'access_token': 'verified-session-token',
            },
        ) as verify_otp:
            confirmation = self.client.get(
                f'{reverse("accounts:confirm")}?token_hash=test-token-hash&type=email&next=%2Fdashboard%2F'
            )
        login_url = f'{reverse("accounts:login")}?next=%2Fdashboard%2F'
        self.assertRedirects(confirmation, login_url, fetch_redirect_response=False)
        verify_otp.assert_called_once_with('test-token-hash', 'email')

        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.email_verified)
        self.assertNotIn('_auth_user_id', self.client.session)

        login_page = self.client.get(login_url)
        self.assertEqual(login_page.status_code, 200)
        self.assertContains(login_page, 'Your email is confirmed. Please sign in to continue.')
        self.assertContains(login_page, f'name="next" value="{reverse("wellness:dashboard")}"')
        with patch(
            'apps.accounts.views.supabase_auth.sign_in_with_password',
            return_value={
                'user': {
                    'id': auth_id,
                    'email': user.email,
                    'email_confirmed_at': '2026-01-01T00:00:00Z',
                },
                'access_token': 'signed-in-session-token',
            },
        ) as sign_in:
            signed_in = self.client.post(reverse('accounts:login'), {
                'username': user.email,
                'password': 'safe-test-pass-123',
                'next': reverse('wellness:dashboard'),
            })
        sign_in.assert_called_once_with(user.email, 'safe-test-pass-123')
        self.assertRedirects(signed_in, reverse('wellness:dashboard'), fetch_redirect_response=False)
        self.assertEqual(str(user.pk), self.client.session['_auth_user_id'])
        self.assertEqual(self.client.get(reverse('wellness:dashboard')).status_code, 200)

    @patch('apps.accounts.views.supabase_auth.verify_otp')
    @patch('apps.accounts.views.supabase_auth.sign_up')
    def test_counsellor_email_confirmation_does_not_bypass_admin_approval(self, supabase_sign_up, verify_otp):
        auth_id = '55555555-5555-4555-8555-555555555555'
        supabase_sign_up.return_value = {
            'id': auth_id,
            'email': 'pending-counsellor@example.test',
            'identities': [{'identity_id': 'supabase-identity'}],
            'user_metadata': {'username': 'pending-counsellor'},
        }
        response = self.client.post(reverse('accounts:register'), {
            'account_role': 'therapist',
            'username': 'pending-counsellor',
            'email': 'pending-counsellor@example.test',
            'full_name': 'Pending Counsellor',
            'password': 'safe-test-pass-123',
            'confirm_password': 'safe-test-pass-123',
            'specialization': 'Anxiety support',
            'credentials': 'Counselling certification',
        })

        self.assertRedirects(response, '/auth/login/?role=therapist')
        user = User.objects.get(username='pending-counsellor')
        self.assertFalse(user.is_active)
        self.assertFalse(user.email_verified)
        verify_otp.return_value = {
            'user': {
                'id': auth_id,
                'email': user.email,
                'email_confirmed_at': '2026-01-01T00:00:00Z',
                'user_metadata': {'username': 'pending-counsellor'},
            },
        }

        confirmation = self.client.get(
            f'{reverse("accounts:confirm")}?token_hash=counsellor-token&type=email'
        )
        self.assertRedirects(
            confirmation,
            '/auth/login/?role=therapist',
            fetch_redirect_response=False,
        )

        user.refresh_from_db()
        self.assertTrue(user.email_verified)
        self.assertFalse(user.is_active)

    @patch('apps.accounts.views.supabase_auth.update_password')
    @patch('apps.accounts.views.supabase_auth.verify_otp')
    def test_supabase_password_recovery_updates_password_and_keeps_session(self, verify_otp, update_password):
        auth_id = '77777777-7777-4777-8777-777777777777'
        user = User.objects.create_user(
            username='supabase-recovery-user',
            email='supabase-recovery@example.test',
            password=None,
            email_verified=True,
            supabase_auth_id=auth_id,
        )
        verify_otp.return_value = {
            'user': {
                'id': auth_id,
                'email': user.email,
                'email_confirmed_at': '2026-01-01T00:00:00Z',
            },
            'access_token': 'recovery-session-token',
        }

        confirmation = self.client.get(
            f'{reverse("accounts:confirm")}?token_hash=recovery-token&type=recovery'
        )
        self.assertRedirects(
            confirmation,
            reverse('accounts:reset_password'),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.session['_supabase_recovery_access_token'], 'recovery-session-token')

        response = self.client.post(reverse('accounts:reset_password'), {
            'new_password': 'replacement-safe-pass-123',
            'confirm_password': 'replacement-safe-pass-123',
        })

        self.assertRedirects(response, reverse('wellness:dashboard'), fetch_redirect_response=False)
        update_password.assert_called_once_with('recovery-session-token', 'replacement-safe-pass-123')
        self.assertNotIn('_supabase_recovery_access_token', self.client.session)
        self.assertEqual(str(user.pk), self.client.session['_auth_user_id'])
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())

    def test_active_but_unverified_user_cannot_sign_in(self):
        user = User.objects.create_user(
            username='active-unverified-user',
            email='active-unverified@example.test',
            password='safe-test-pass-123',
            is_active=True,
            email_verified=False,
        )

        response = self.client.post(reverse('accounts:login'), {
            'username': user.username,
            'password': 'safe-test-pass-123',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please confirm your email address')
        self.assertNotIn('_auth_user_id', self.client.session)

    @patch(
        'apps.accounts.views.supabase_auth.sign_up',
        side_effect=SupabaseAuthError(
            'Supabase SMTP unavailable',
            code='unexpected_failure',
            status_code=500,
        ),
    )
    def test_supabase_email_failure_does_not_create_an_unconfirmed_account(self, sign_up):
        response = self.client.post(reverse('accounts:register'), {
            'username': 'smtp-failure-user',
            'email': 'smtp-failure@example.test',
            'full_name': 'SMTP Failure',
            'password': 'safe-test-pass-123',
            'confirm_password': 'safe-test-pass-123',
        })

        self.assertEqual(response.status_code, 503)
        self.assertContains(response, 'Check Supabase Auth SMTP', status_code=503)
        self.assertFalse(User.objects.filter(username='smtp-failure-user').exists())
        sign_up.assert_called_once()


class ProfileAvatarUploadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='avatar-user',
            email='avatar@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def make_png_upload(self):
        image_bytes = BytesIO()
        Image.new('RGB', (4, 4), color='teal').save(image_bytes, format='PNG')
        return SimpleUploadedFile('profile.png', image_bytes.getvalue(), content_type='image/png')

    def profile_payload(self, avatar):
        return {
            'full_name': 'Avatar Test User',
            'display_name': 'Avatar Test',
            'email': self.user.email,
            'emergency_contact_name': '',
            'emergency_contact_phone': '',
            'avatar': avatar,
        }

    def test_profile_page_renders_instant_avatar_preview_controls(self):
        response = self.client.get(reverse('accounts:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="profileAvatarInput"')
        self.assertContains(response, 'id="profileAvatarPreview"')
        self.assertContains(response, 'URL.createObjectURL(file)')

    @override_settings(IS_VERCEL=True, SUPABASE_URL='https://supabase.example.test')
    @patch.dict('os.environ', {'SUPABASE_SERVICE_ROLE_KEY': 'server-only-test-secret', 'SUPABASE_STORAGE_BUCKET': 'avatars'})
    @patch('apps.accounts.views.http_requests.post')
    def test_avatar_upload_saves_supabase_public_url(self, upload_request):
        upload_request.return_value = Mock()

        response = self.client.post(reverse('accounts:profile'), self.profile_payload(self.make_png_upload()))

        self.user.refresh_from_db()
        self.assertRedirects(response, reverse('accounts:profile'))
        self.assertEqual(
            self.user.avatar_url.split('/storage/v1/object/public/avatars/')[0],
            'https://supabase.example.test',
        )
        self.assertTrue(self.user.avatar_url.endswith('.png'))
        self.assertFalse(self.user.avatar)
        self.assertEqual(
            upload_request.call_args.args[0].split('/storage/v1/object/avatars/')[0],
            'https://supabase.example.test',
        )

    @override_settings(IS_VERCEL=True, SUPABASE_URL='https://supabase.example.test')
    @patch.dict('os.environ', {'SUPABASE_SERVICE_ROLE_KEY': 'server-only-test-secret'})
    @patch('apps.accounts.views.http_requests.post')
    def test_invalid_image_is_not_uploaded(self, upload_request):
        invalid_upload = SimpleUploadedFile('not-image.png', b'not an image', content_type='image/png')

        self.client.post(reverse('accounts:profile'), self.profile_payload(invalid_upload))

        upload_request.assert_not_called()
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar_url)

    @override_settings(IS_VERCEL=True, SUPABASE_URL='https://supabase.example.test')
    @patch.dict('os.environ', {}, clear=True)
    @patch('apps.accounts.views.http_requests.post')
    def test_missing_storage_credentials_do_not_write_local_avatar(self, upload_request):
        self.client.post(reverse('accounts:profile'), self.profile_payload(self.make_png_upload()))

        upload_request.assert_not_called()
        self.user.refresh_from_db()
        self.assertTrue(self.user.avatar_data)
        self.assertTrue(self.user.avatar_url.startswith(f'/profile/avatar/{self.user.pk}/'))
        self.assertFalse(self.user.avatar)

    @override_settings(IS_VERCEL=True)
    def test_vercel_ignores_legacy_local_avatar_file(self):
        self.user.avatar = 'avatars/chat.jpeg'
        self.user.avatar_url = ''

        self.assertIsNone(self.user.avatar_display_url)

    @override_settings(IS_VERCEL=True)
    def test_vercel_prefers_persistent_supabase_avatar_url(self):
        self.user.avatar = 'avatars/chat.jpeg'
        self.user.avatar_url = 'https://supabase.example.test/storage/v1/object/public/avatars/user/photo.jpg'

        self.assertEqual(self.user.avatar_display_url, self.user.avatar_url)

    @override_settings(IS_VERCEL=False)
    def test_database_avatar_upload_and_replacement(self):
        first_upload = self.make_png_upload()
        response = self.client.post(reverse('accounts:profile'), self.profile_payload(first_upload))
        self.assertRedirects(response, reverse('accounts:profile'))

        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.avatar_data)
        self.assertEqual(self.user.avatar_content_type, 'image/png')
        self.assertIn(f'/profile/avatar/{self.user.pk}/', self.user.avatar_url)
        first_data = bytes(self.user.avatar_data)

        avatar_resp = self.client.get(reverse('accounts:profile_avatar', args=[self.user.pk]))
        self.assertEqual(avatar_resp.status_code, 200)
        self.assertEqual(avatar_resp['Content-Type'], 'image/png')
        self.assertEqual(avatar_resp.content, first_data)

        # Replace existing profile photo with a JPEG image
        jpeg_bytes = BytesIO()
        Image.new('RGB', (6, 6), color='purple').save(jpeg_bytes, format='JPEG')
        second_upload = SimpleUploadedFile('new_photo.jpg', jpeg_bytes.getvalue(), content_type='image/jpeg')
        self.client.post(reverse('accounts:profile'), self.profile_payload(second_upload))

        self.user.refresh_from_db()
        self.assertEqual(self.user.avatar_content_type, 'image/jpeg')
        self.assertNotEqual(bytes(self.user.avatar_data), first_data)

        replaced_resp = self.client.get(reverse('accounts:profile_avatar', args=[self.user.pk]))
        self.assertEqual(replaced_resp.status_code, 200)
        self.assertEqual(replaced_resp['Content-Type'], 'image/jpeg')
        self.assertEqual(replaced_resp.content, bytes(self.user.avatar_data))

        # Remove profile photo
        self.client.post(reverse('accounts:profile'), {
            'full_name': 'Avatar Test User',
            'display_name': 'Avatar Test',
            'email': self.user.email,
            'remove_avatar': '1',
        })
        self.user.refresh_from_db()
        self.assertFalse(self.user.avatar_data)
        self.assertIsNone(self.user.avatar_display_url)
