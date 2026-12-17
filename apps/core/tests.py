from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from apps.administration.models import CrisisResource, TeamMember


class LandingPageTests(TestCase):
    def test_landing_page_uses_background_image_and_excludes_removed_sections(self):
        self.assertIsNotNone(finders.find('images/landing-hero-bg.jpg'))

        response = self.client.get(reverse('core:index'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '/static/images/landing-hero-bg.jpg')
        self.assertNotContains(response, "Today's Check-in")
        self.assertNotContains(response, '15K+')
        self.assertNotContains(response, '98%')
        self.assertNotContains(response, '400+')
        self.assertNotContains(response, 'Voices of Serenity &amp; Healing')
        self.assertNotContains(response, 'Mercy K.')


class AboutAndCrisisSupportTests(TestCase):
    def test_about_page_shows_founder_and_cofounder_without_removed_members(self):
        TeamMember.objects.create(
            full_name='Bonface Mwongera',
            role='Founder',
            bio='Founder of Zenalyze.',
            initials='BM',
            display_order=1,
            status='active',
        )
        TeamMember.objects.create(
            full_name='James',
            role='Co-Founder',
            bio='Co-Founder of Zenalyze.',
            initials='J',
            display_order=2,
            status='active',
        )

        response = self.client.get(reverse('core:about'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Bonface Mwongera')
        self.assertContains(response, 'Founder')
        self.assertContains(response, 'James')
        self.assertContains(response, 'Co-Founder')
        self.assertNotContains(response, 'Kevin Omondi')
        self.assertNotContains(response, 'Sarah Wanjiku')

    def test_crisis_support_renders_kenya_red_cross_1199(self):
        CrisisResource.objects.create(
            resource_name='Kenya Red Cross Counseling Hotline',
            phone_number='1199',
            description='Toll-free, 24/7 on-call counseling, psychological support, and referrals.',
            category='Counseling Hotline',
            hours='24/7 Toll-Free',
            priority=100,
            is_active=True,
        )

        response = self.client.get(reverse('core:crisis_help'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Kenya Red Cross Counseling Hotline')
        self.assertContains(response, 'Call 1199')
        self.assertContains(response, '24/7 on-call counseling, psychological support, and referrals')


class LegalPagesTests(TestCase):
    def test_terms_and_privacy_pages_render_updated_content(self):
        terms_resp = self.client.get(reverse('core:terms'))
        self.assertEqual(terms_resp.status_code, 200)
        self.assertContains(terms_resp, 'Effective Date: September 2026')
        self.assertContains(terms_resp, '1.1. Binding Agreement.')
        self.assertContains(terms_resp, '2.1. Not Healthcare.')
        self.assertContains(terms_resp, '3.2. Prohibited Conduct.')
        self.assertContains(terms_resp, '5.3. Total Liability.')
        self.assertNotContains(terms_resp, '[insert')

        privacy_resp = self.client.get(reverse('core:privacy'))
        self.assertEqual(privacy_resp.status_code, 200)
        self.assertContains(privacy_resp, 'Effective Date: September 2026')
        self.assertContains(privacy_resp, 'Our Privacy Commitment')
        self.assertContains(privacy_resp, '1.4. Technical Usage Data:')
        self.assertContains(privacy_resp, '2.1. Encryption.')
        self.assertContains(privacy_resp, '3.3. Permanent Deletion.')
        self.assertContains(privacy_resp, 'contact Zenalyze through the contact page')
        self.assertNotContains(privacy_resp, 'initiated directly within your account settings panel')

