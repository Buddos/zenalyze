import base64
import json
import tempfile

from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from datetime import timedelta
from unittest.mock import patch

from apps.administration.models import ContentModeration
from apps.notifications.models import Notification
from apps.wellness.models import Exercise, UserExerciseSession

from .models import (
    AnonymousChatReport,
    AnonymousChatSession,
    AnonymousMessage,
    ChatBlacklist,
    CommunityBlock,
    CommunityMessage,
    CommunityPost,
    GroupCounsellingRegistration,
    GroupCounsellingSession,
    MediaAsset,
    PostBookmark,
    PostMedia,
)
from .moderation import analyze_chat_message


User = get_user_model()


class ZenaAssistantNavigationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='zena-assistant-user',
            email='zena-assistant@example.test',
            password='safe-test-pass-123',
        )

    def test_ai_assistant_page_is_native_and_uses_authenticated_wellness_api(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('community:ai_chat'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Zenalyze AI Companion')
        self.assertContains(response, 'href="/ai-chat/" class="nav-link active"')
        self.assertContains(response, '/api/wellness-ai/')
        self.assertContains(response, 'external_ai_processing')
        self.assertContains(response, 'data-message-list')
        self.assertNotContains(response, 'zen-ai-34.lovable.app')
        self.assertNotContains(response, '<iframe')
        self.assertNotContains(response, 'Open in new tab')

    def test_ai_assistant_page_requires_authentication(self):
        response = self.client.get(reverse('community:ai_chat'))

        self.assertEqual(response.status_code, 302)
        self.assertIn('/auth/login/', response.url)

    def test_group_counselling_page_uses_brief_privacy_copy(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('community:group_counselling'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please respect what others share.')
        self.assertNotContains(response, 'cannot guarantee that other participants')


class MediaPostTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.settings_override.enable()
        self.user = User.objects.create_user(
            username='community-member',
            email='community@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def tearDown(self):
        self.settings_override.disable()
        self.media_dir.cleanup()

    def image_upload(self, name='image.jpg'):
        return SimpleUploadedFile(name, b'image-content', content_type='image/jpeg')

    def test_media_post_is_immediately_visible_in_community_stories(self):
        response = self.client.post(reverse('community:create_post'), {
            'content': 'A visual reflection',
            'media_files': [self.image_upload()],
        })

        post = CommunityPost.objects.get()
        asset = MediaAsset.objects.get()
        self.assertRedirects(response, reverse('community:community'))
        self.assertEqual(post.moderation_status, 'visible')
        self.assertEqual(asset.asset_type, 'image')
        self.assertEqual(PostMedia.objects.get(post=post).position, 0)

        feed_response = self.client.get(reverse('community:community'))
        self.assertTrue(feed_response.context['posts'].filter(pk=post.pk).exists())
        self.assertContains(feed_response, 'A visual reflection')

    def test_text_only_post_is_visible_without_moderation(self):
        self.client.post(reverse('community:create_post'), {
            'title': 'A small win',
            'content': 'I took a mindful break today.',
        })

        post = CommunityPost.objects.get()
        self.assertEqual(post.moderation_status, 'visible')
        self.assertFalse(ContentModeration.objects.exists())

    def test_more_than_six_images_are_rejected(self):
        self.client.post(reverse('community:create_post'), {
            'content': 'Too many images',
            'media_files': [self.image_upload(f'image-{index}.jpg') for index in range(7)],
        })

        self.assertFalse(CommunityPost.objects.exists())
        self.assertFalse(MediaAsset.objects.exists())


class PublishedPracticeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='practice-member',
            email='practice@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_practice_page_only_shows_published_matching_category(self):
        breathing = Exercise.objects.create(
            title='Breathing practice',
            category='breathing',
            is_guided=True,
            instructions='Breathe slowly.',
            status='published',
        )
        Exercise.objects.create(
            title='Draft practice',
            category='breathing',
            status='draft',
        )
        Exercise.objects.create(
            title='Published yoga',
            category='yoga_flow',
            status='published',
        )

        response = self.client.get(reverse('wellness:exercises'), {'cat': 'breathing'})

        self.assertEqual(list(response.context['exercises']), [breathing])
        self.assertContains(response, 'Breathing practice')
        self.assertNotContains(response, 'Draft practice')
        self.assertNotContains(response, 'Published yoga')

    def test_session_completes_at_ninety_percent(self):
        exercise = Exercise.objects.create(
            title='One minute practice',
            category='breathing',
            duration_minutes=1,
            is_guided=True,
            status='published',
        )
        start_response = self.client.post(reverse('wellness:start_exercise_session', args=[exercise.id]))
        session_id = start_response.json()['session_id']

        before_threshold = self.client.post(
            reverse('wellness:update_exercise_session', args=[session_id]),
            data=json.dumps({'progress_seconds': 53}),
            content_type='application/json',
        )
        self.assertFalse(before_threshold.json()['completed'])
        practice_page = self.client.get(reverse('wellness:exercises'))
        dashboard_page = self.client.get(reverse('wellness:dashboard'))
        self.assertEqual(practice_page.context['continue_session'].id, session_id)
        self.assertEqual(dashboard_page.context['continue_session'].id, session_id)

        at_threshold = self.client.post(
            reverse('wellness:update_exercise_session', args=[session_id]),
            data=json.dumps({'progress_seconds': 54}),
            content_type='application/json',
        )
        self.assertTrue(at_threshold.json()['completed'])
        self.assertTrue(UserExerciseSession.objects.get(id=session_id).completed)


class AnonymousPeerSyncTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='anonymous-peer-one',
            email='anonymous-peer-one@example.test',
            password='safe-test-pass-123',
        )
        self.peer = User.objects.create_user(
            username='anonymous-peer-two',
            email='anonymous-peer-two@example.test',
            password='safe-test-pass-123',
        )
        self.session = AnonymousChatSession.objects.create(
            session_code='SYNC42',
            participant1=self.user,
            topic='Anxiety and constant worrying',
        )
        self.client.force_login(self.user)

    def test_waiting_page_has_background_match_transition_without_page_reload(self):
        response = self.client.get(reverse('community:anonymous_chat'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'showMatchedChatWithoutReload();')
        self.assertNotContains(response, 'window.location.reload()')

        self.session.participant2 = self.peer
        self.session.status = 'active'
        self.session.save(update_fields=['participant2', 'status'])

        matched_page = self.client.get(reverse('community:anonymous_chat'))
        self.assertContains(matched_page, 'id="activeChatBox"')
        self.assertContains(matched_page, reverse('community:poll_anon_messages', args=[self.session.session_code]))
        self.assertContains(matched_page, reverse('community:send_anon_message', args=[self.session.session_code]))
        self.assertNotContains(matched_page, '/community/anonymous-chat/')

    def test_matched_peers_chat_freely_and_leave_wipes_history(self):
        self.session.delete()
        peer_client = self.client_class()
        peer_client.force_login(self.peer)

        # Peer 1 searches for match on Anxiety & Panic
        self.client.post(reverse('community:match_anon_chat'), {'topic': 'Anxiety and constant worrying'})
        # Peer 2 searches on same topic -> matched into active session
        peer_client.post(reverse('community:match_anon_chat'), {'topic': 'Anxiety and constant worrying'})

        active_session = AnonymousChatSession.objects.get(status='active')
        self.assertEqual(active_session.participant1, self.user)
        self.assertEqual(active_session.participant2, self.peer)

        # Polling succeeds (200 OK, not 404/expired) and session stays active
        poll_resp = self.client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(poll_resp.status_code, 200)
        self.assertEqual(poll_resp.json()['session_status'], 'active')
        self.assertNotIn('topic', poll_resp.json())

        # Both peers exchange only public keys and opaque encrypted envelopes.
        key_url = reverse('community:anon_chat_keys', args=[active_session.session_code])
        first_public_key = base64.b64encode(b'\x04' + b'a' * 64).decode('ascii')
        second_public_key = base64.b64encode(b'\x04' + b'b' * 64).decode('ascii')
        self.assertEqual(self.client.post(
            key_url,
            data=json.dumps({'public_key': first_public_key}),
            content_type='application/json',
        ).status_code, 200)
        self.assertEqual(peer_client.post(
            key_url,
            data=json.dumps({'public_key': second_public_key}),
            content_type='application/json',
        ).status_code, 200)
        ciphertext = json.dumps({
            'version': 1,
            'iv': base64.b64encode(b'i' * 12).decode('ascii'),
            'ciphertext': base64.b64encode(b'c' * 24).decode('ascii'),
        })
        send_resp = self.client.post(
            reverse('community:send_anon_message', args=[active_session.session_code]),
            data=json.dumps({'ciphertext': ciphertext}),
            content_type='application/json',
        )
        self.assertEqual(send_resp.status_code, 200)
        self.assertNotIn('text', send_resp.json()['message'])

        peer_poll = peer_client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(peer_poll.status_code, 200)
        self.assertEqual(len(peer_poll.json()['messages']), 1)
        self.assertEqual(peer_poll.json()['messages'][0]['ciphertext'], ciphertext)
        self.assertNotIn('text', peer_poll.json()['messages'][0])
        self.assertFalse(peer_poll.json()['messages'][0]['is_mine'])

        # Leaving wipes all messages and ends session
        self.client.post(reverse('community:end_anon_chat', args=[active_session.session_code]))
        active_session.refresh_from_db()
        self.assertEqual(active_session.status, 'ended')
        self.assertEqual(AnonymousMessage.objects.filter(session=active_session).count(), 0)

        after_end_poll = peer_client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(after_end_poll.json()['session_status'], 'ended')
        self.assertEqual(after_end_poll.json()['messages'], [])

    def test_matching_uses_any_shared_topic_and_avoids_previous_peers(self):
        self.session.delete()
        peer_client = self.client_class()
        peer_client.force_login(self.peer)

        self.client.post(reverse('community:match_anon_chat'), {
            'topics': ['Academic pressure', 'Financial struggles'],
            'topic': 'Academic pressure',
            'support_preference': 'listen',
        })
        peer_client.post(reverse('community:match_anon_chat'), {
            'topics': ['Career uncertainty', 'Financial struggles'],
            'topic': 'Career uncertainty',
            'support_preference': 'open',
        })

        session = AnonymousChatSession.objects.get(status='active')
        self.assertEqual(session.participant1, self.user)
        self.assertEqual(session.participant2, self.peer)
        self.assertEqual(session.participant1_topics, ['Academic pressure', 'Financial struggles'])
        self.assertEqual(session.participant2_topics, ['Career uncertainty', 'Financial struggles'])

        self.client.post(reverse('community:end_anon_chat', args=[session.session_code]))
        self.client.post(reverse('community:match_anon_chat'), {
            'topics': ['Academic pressure', 'Financial struggles'],
            'topic': 'Academic pressure',
        })
        peer_client.post(reverse('community:match_anon_chat'), {
            'topics': ['Career uncertainty', 'Financial struggles'],
            'topic': 'Career uncertainty',
        })

        self.assertFalse(AnonymousChatSession.objects.filter(status='active').exists())
        self.assertEqual(
            AnonymousChatSession.objects.filter(status='waiting', participant2__isnull=True).count(),
            2,
        )

    def test_matching_prioritizes_compatible_support_preferences(self):
        self.session.delete()
        compatible_peer = User.objects.create_user(
            username='anonymous-peer-compatible',
            email='anonymous-peer-compatible@example.test',
            password='safe-test-pass-123',
        )
        AnonymousChatSession.objects.create(
            session_code='INCOMP',
            participant1=self.peer,
            participant1_topics=['Career uncertainty', 'Financial struggles'],
            participant1_support_preference='practical_encouragement',
            status='waiting',
        )
        AnonymousChatSession.objects.create(
            session_code='COMPAT',
            participant1=compatible_peer,
            participant1_topics=['Family challenges', 'Financial struggles'],
            participant1_support_preference='open',
            status='waiting',
        )
        self.client.post(reverse('community:match_anon_chat'), {
            'topics': ['Academic pressure', 'Financial struggles'],
            'topic': 'Academic pressure',
            'support_preference': 'listen',
        })

        session = AnonymousChatSession.objects.get(status='active')
        self.assertEqual(session.participant2, self.user)
        self.assertEqual(session.participant1, compatible_peer)

    def test_only_ciphertext_is_stored_and_blocking_ends_and_wipes_chat(self):
        self.session.participant2 = self.peer
        self.session.status = 'active'
        self.session.save(update_fields=['participant2', 'status'])
        self.client.force_login(self.user)
        peer_client = self.client_class()
        peer_client.force_login(self.peer)
        key_url = reverse('community:anon_chat_keys', args=[self.session.session_code])
        for client, public_key in (
            (self.client, base64.b64encode(b'\x04' + b'a' * 64).decode('ascii')),
            (peer_client, base64.b64encode(b'\x04' + b'b' * 64).decode('ascii')),
        ):
            response = client.post(
                key_url,
                data=json.dumps({'public_key': public_key}),
                content_type='application/json',
            )
            self.assertEqual(response.status_code, 200)

        plaintext = 'A private peer message'
        plain_send = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data=json.dumps({'message': plaintext}),
            content_type='application/json',
        )
        self.assertEqual(plain_send.status_code, 400)
        ciphertext = json.dumps({
            'version': 1,
            'iv': base64.b64encode(b'i' * 12).decode('ascii'),
            'ciphertext': base64.b64encode(b'c' * 24).decode('ascii'),
        })
        send = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data=json.dumps({'ciphertext': ciphertext}),
            content_type='application/json',
        )
        self.assertEqual(send.status_code, 200)
        message = AnonymousMessage.objects.get(session=self.session)
        self.assertEqual(message.message_ciphertext, ciphertext)
        self.assertNotIn(plaintext, message.message_ciphertext)
        self.assertNotIn(plaintext, send.content.decode())

        blocked = self.client.post(reverse('community:block_anon_peer', args=[self.session.session_code]))
        self.assertRedirects(blocked, reverse('community:anonymous_chat'))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, 'ended')
        self.assertEqual(self.session.participant1_public_key, '')
        self.assertEqual(self.session.participant1_topics, [])
        self.assertFalse(AnonymousMessage.objects.filter(session=self.session).exists())
        self.assertTrue(CommunityBlock.objects.filter(blocker=self.user, blocked_user=self.peer).exists())

    def test_anonymous_chat_report_records_moderation_and_wipes_messages(self):
        self.session.participant2 = self.peer
        self.session.status = 'active'
        self.session.save(update_fields=['participant2', 'status'])
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('community:report_anon_peer', args=[self.session.session_code]),
            {'reason': 'harassment', 'details': 'Repeated unwanted messages'},
        )
        self.assertRedirects(response, reverse('community:anonymous_chat'))
        self.assertTrue(
            AnonymousChatReport.objects.filter(
                reporter=self.user,
                reported_user=self.peer,
                reason='harassment',
            ).exists()
        )
        self.assertTrue(
            ContentModeration.objects.filter(
                content_type='anonymous_chat',
                content_id=self.session.id,
            ).exists()
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, 'ended')

    def test_inactive_anonymous_chat_expires_and_wipes_encrypted_messages(self):
        self.session.participant2 = self.peer
        self.session.status = 'active'
        self.session.last_activity_at = timezone.now() - timedelta(minutes=31)
        self.session.save(update_fields=['participant2', 'status', 'last_activity_at'])
        AnonymousMessage.objects.create(
            session=self.session,
            user=self.user,
            message_ciphertext=json.dumps({
                'version': 1,
                'iv': base64.b64encode(b'i' * 12).decode('ascii'),
                'ciphertext': base64.b64encode(b'c' * 24).decode('ascii'),
            }),
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse('community:poll_anon_messages', args=[self.session.session_code]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['session_status'], 'ended')
        self.assertFalse(AnonymousMessage.objects.filter(session=self.session).exists())

    def test_anonymous_message_and_typing_apis_reject_malformed_json(self):
        self.session.participant2 = self.peer
        self.session.status = 'active'
        self.session.save(update_fields=['participant2', 'status'])
        self.client.force_login(self.user)

        invalid_message = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data='not-json',
            content_type='application/json',
        )
        self.assertEqual(invalid_message.status_code, 400)
        self.assertEqual(invalid_message.json()['message'], 'Invalid JSON payload.')

        non_object_message = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data=json.dumps(['message']),
            content_type='application/json',
        )
        self.assertEqual(non_object_message.status_code, 400)
        self.assertEqual(non_object_message.json()['message'], 'Expected a JSON object.')

        invalid_typing = self.client.post(
            reverse('community:typing_anon_chat', args=[self.session.session_code]),
            data='not-json',
            content_type='application/json',
        )
        self.assertEqual(invalid_typing.status_code, 400)
        self.assertEqual(invalid_typing.json()['message'], 'Invalid JSON payload.')


class PeerSupportSafetyTests(TestCase):
    def setUp(self):
        self.member = User.objects.create_user(
            username='support_member',
            email='support-member@example.test',
            password='safe-test-pass-123',
        )
        self.peer = User.objects.create_user(
            username='support_peer',
            email='support-peer@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.member)

    def test_search_bookmark_and_block_controls_apply_to_peer_support(self):
        visible_post = CommunityPost.objects.create(
            user=self.peer,
            title='Stress at school',
            content='How do you manage academic pressure?',
            category='Academic and University Life',
        )
        unrelated_post = CommunityPost.objects.create(
            user=self.member,
            title='A small win',
            content='I tried breathing today.',
            category='Personal Growth',
        )
        saved = self.client.post(reverse('community:bookmark_post', args=[unrelated_post.id]))
        self.assertEqual(saved.json(), {'status': 'ok', 'saved': True})
        self.assertTrue(PostBookmark.objects.filter(post=unrelated_post, user=self.member).exists())

        search = self.client.get(reverse('community:community'), {'q': 'academic'})
        self.assertContains(search, 'Stress at school')
        self.assertNotContains(search, 'A small win')

        reported_post = CommunityPost.objects.create(
            user=self.peer,
            title='Reported discussion',
            content='This post must not be featured as trending.',
            is_reported=True,
        )
        trending = self.client.get(reverse('community:community'), {'feed': 'trending'})
        self.assertFalse(trending.context['posts'].filter(id=reported_post.id).exists())

        self.client.post(reverse('community:block_user', args=[self.peer.id]))
        self.assertFalse(
            self.client.get(reverse('community:community')).context['posts'].filter(id=visible_post.id).exists()
        )
        self.assertContains(self.client.get(reverse('community:community_safety')), 'support_peer')

    def test_support_matching_explains_options_and_crisis_route(self):
        response = self.client.get(reverse('community:support_matching'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('community:community'))
        self.assertContains(response, reverse('community:anonymous_chat'))
        self.assertContains(response, reverse('community:group_counselling'))
        self.assertContains(response, reverse('therapists:index'))
        self.assertContains(response, reverse('wellness:crisis_help'))
        self.assertContains(response, 'Peer matches are not counsellors')
        safety = self.client.get(reverse('community:community_safety'))
        self.assertContains(safety, 'Community guidelines')
        self.assertContains(safety, reverse('wellness:crisis_help'))


class GroupCounsellingTests(TestCase):
    def setUp(self):
        self.member = User.objects.create_user(
            username='group_member',
            email='group-member@example.test',
            password='safe-test-pass-123',
        )
        self.facilitator_user = User.objects.create_user(
            username='group_facilitator',
            email='group-facilitator@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        from apps.therapists.models import Therapist

        self.facilitator = Therapist.objects.create(
            user=self.facilitator_user,
            name='Verified Group Facilitator',
            is_active=True,
            is_verified=True,
        )
        self.session = GroupCounsellingSession.objects.create(
            title='Managing Stress Together',
            description='A facilitated group for stress management.',
            category='stress_management',
            facilitator=self.facilitator,
            starts_at=timezone.now() + timedelta(days=2),
            capacity=1,
            session_format='virtual',
            virtual_meeting_url='https://meet.example.test/private-room',
        )

    def test_professional_groups_page_uses_prefetched_registration_counts(self):
        self.client.force_login(self.facilitator_user)
        additional_sessions = []
        for index in range(3):
            additional_sessions.append(
                GroupCounsellingSession.objects.create(
                    title=f'Additional Group {index}',
                    description='A facilitated group.',
                    category='stress_management',
                    facilitator=self.facilitator,
                    starts_at=timezone.now() + timedelta(days=index + 3),
                    session_format='virtual',
                )
            )
        GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
        )
        GroupCounsellingRegistration.objects.create(
            session=additional_sessions[0],
            participant=self.member,
            status='cancelled',
        )

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse('professional_portal:groups'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1 / 1')
        self.assertContains(response, '0 / 12')
        registration_count_queries = [
            query['sql']
            for query in captured
            if 'count(' in query['sql'].lower()
            and 'groupcounsellingregistration' in query['sql'].lower()
        ]
        self.assertEqual(registration_count_queries, [])

    def test_registration_enforces_capacity_and_notifies_member_and_facilitator(self):
        self.client.force_login(self.member)
        detail = self.client.get(reverse('community:group_counselling_detail', args=[self.session.id]))
        self.assertNotContains(detail, 'meet.example.test')
        self.assertContains(detail, 'Room access is limited to registered participants.')
        self.assertNotContains(detail, 'The facilitator has not provided a virtual meeting link yet.')
        response = self.client.post(reverse('community:group_counselling_register', args=[self.session.id]), {
            'attendee_name': 'Chosen Session Name',
            'attendee_email': 'chosen@example.test',
            'anonymous_to_participants': '1',
        })
        self.assertRedirects(response, reverse('community:group_counselling_detail', args=[self.session.id]))
        registration = GroupCounsellingRegistration.objects.get(session=self.session, participant=self.member)
        self.assertEqual(registration.status, 'registered')
        self.assertEqual(registration.attendee_name, 'Chosen Session Name')
        self.assertEqual(registration.attendee_email, 'chosen@example.test')
        self.assertTrue(registration.anonymous_to_participants)
        self.assertTrue(Notification.objects.filter(user=self.member, title__icontains='Registration confirmed').exists())
        facilitator_notification = Notification.objects.get(
            user=self.facilitator_user,
            title__icontains='New group participant',
        )
        self.assertIn('Chosen Session Name', facilitator_notification.message)
        self.assertNotIn('chosen@example.test', facilitator_notification.message)
        self.client.force_login(self.facilitator_user)
        self.assertContains(
            self.client.get(reverse('professional_portal:groups')),
            'Chosen Session Name',
        )
        self.assertContains(
            self.client.get(reverse('professional_portal:groups')),
            'chosen@example.test',
        )
        self.assertContains(
            self.client.get(reverse('professional_portal:groups')),
            'Anonymous to other participants',
        )
        self.client.force_login(self.member)
        self.assertContains(
            self.client.get(reverse('community:group_counselling_detail', args=[self.session.id])),
            'meet.example.test/private-room',
        )

        another_member = User.objects.create_user(
            username='second_group_member',
            email='second-group-member@example.test',
            password='safe-test-pass-123',
        )
        other_client = self.client_class()
        other_client.force_login(another_member)
        other_client.post(reverse('community:group_counselling_register', args=[self.session.id]))
        self.assertFalse(
            GroupCounsellingRegistration.objects.filter(session=self.session, participant=another_member).exists()
        )
        self.session.status = 'cancelled'
        self.session.save(update_fields=['status'])
        self.assertNotContains(
            self.client.get(reverse('community:group_counselling_detail', args=[self.session.id])),
            'meet.example.test/private-room',
        )

    def test_user_cannot_register_again_after_canceling(self):
        self.client.force_login(self.member)
        registration_url = reverse('community:group_counselling_register', args=[self.session.id])
        cancel_url = reverse('community:group_counselling_cancel', args=[self.session.id])

        self.client.post(registration_url)
        self.client.post(registration_url)
        registration = GroupCounsellingRegistration.objects.get(
            session=self.session,
            participant=self.member,
        )
        self.assertEqual(registration.status, 'registered')
        self.assertEqual(
            GroupCounsellingRegistration.objects.filter(
                session=self.session,
                participant=self.member,
            ).count(),
            1,
        )

        self.client.post(cancel_url)
        registration.refresh_from_db()
        self.assertEqual(registration.status, 'cancelled')

        self.client.post(registration_url)
        registration.refresh_from_db()
        self.assertEqual(registration.status, 'cancelled')
        self.assertEqual(
            GroupCounsellingRegistration.objects.filter(
                session=self.session,
                participant=self.member,
            ).count(),
            1,
        )

    def test_registration_deadline_closes_signups_and_hides_sessions_after_thirty_minutes(self):
        now = timezone.now()
        self.session.registration_deadline = now - timedelta(minutes=15)
        self.session.save(update_fields=['registration_deadline'])
        self.client.force_login(self.member)

        listing = self.client.get(reverse('community:group_counselling'))
        self.assertContains(listing, self.session.title)
        self.assertContains(listing, 'Registration closed')
        self.assertContains(listing, 'Starts in')
        detail = self.client.get(reverse('community:group_counselling_detail', args=[self.session.id]))
        self.assertContains(detail, 'Registration is closed for this group.')
        self.client.post(reverse('community:group_counselling_register', args=[self.session.id]))
        self.assertFalse(
            GroupCounsellingRegistration.objects.filter(session=self.session, participant=self.member).exists()
        )

        self.session.registration_deadline = now - timedelta(minutes=31)
        self.session.save(update_fields=['registration_deadline'])
        hidden_listing = self.client.get(reverse('community:group_counselling'))
        self.assertNotContains(hidden_listing, self.session.title)

    def test_verified_facilitator_can_publish_group_and_record_attendance(self):
        self.client.force_login(self.facilitator_user)
        create = self.client.post(reverse('professional_portal:groups'), {
            'action': 'create',
            'title': 'Anxiety Support Group',
            'description': 'A guided group.',
            'category': 'anxiety_support',
            'starts_at': (timezone.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M'),
            'duration_minutes': '60',
            'capacity': '8',
            'session_format': 'virtual',
            'registration_deadline': (timezone.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'),
        })
        self.assertRedirects(create, reverse('professional_portal:groups'))
        published_session = GroupCounsellingSession.objects.get(title='Anxiety Support Group')
        self.assertIsNotNone(published_session.registration_deadline)
        published_room_url = reverse('community:group_counselling_room', args=[published_session.id])
        self.assertTrue(
            Notification.objects.filter(
                user=self.member,
                title__icontains='New group session',
                link=published_room_url,
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.facilitator_user,
                title__icontains='Your group session is published',
                link=reverse('community:group_counselling_room', args=[published_session.id]),
            ).exists()
        )

        self.client.force_login(self.member)
        unregistered_room_response = self.client.get(published_room_url)
        self.assertRedirects(
            unregistered_room_response,
            reverse('community:group_counselling_detail', args=[published_session.id]),
        )
        self.client.post(reverse('community:group_counselling_register', args=[published_session.id]))
        registered_room_response = self.client.get(published_room_url)
        self.assertEqual(registered_room_response.status_code, 200)
        self.assertEqual(registered_room_response.context['role'], 'participant')

        self.client.post(reverse('community:group_counselling_register', args=[self.session.id]))
        registration = GroupCounsellingRegistration.objects.get(session=self.session, participant=self.member)
        self.session.starts_at = timezone.now() - timedelta(minutes=1)
        self.session.save(update_fields=['starts_at'])

        self.client.force_login(self.facilitator_user)
        self.client.post(reverse('professional_portal:groups'), {
            'action': 'complete_session',
            'session_id': self.session.id,
        })
        self.client.post(reverse('professional_portal:groups'), {
            'action': 'attendance',
            'session_id': self.session.id,
            'registration_id': registration.id,
            'status': 'attended',
        })
        registration.refresh_from_db()
        self.assertEqual(registration.status, 'attended')

        self.client.force_login(self.member)
        self.client.post(reverse('community:group_counselling_feedback', args=[self.session.id]), {
            'feedback': 'The group was supportive.',
        })
        registration.refresh_from_db()
        self.assertEqual(registration.private_feedback, 'The group was supportive.')

    def test_facilitator_can_publish_consecutive_group_sessions(self):
        self.client.force_login(self.facilitator_user)
        starts_at = timezone.now() + timedelta(days=4)

        for index in range(2):
            with self.subTest(session=index):
                response = self.client.post(reverse('professional_portal:groups'), {
                    'action': 'create',
                    'title': f'Consecutive Group {index}',
                    'description': 'A guided group.',
                    'category': 'anxiety_support',
                    'starts_at': (starts_at + timedelta(days=index)).strftime('%Y-%m-%dT%H:%M'),
                    'duration_minutes': '60',
                    'capacity': '8',
                    'session_format': 'virtual',
                })
                self.assertRedirects(response, reverse('professional_portal:groups'))

        self.assertEqual(
            GroupCounsellingSession.objects.filter(
                facilitator=self.facilitator,
                title__startswith='Consecutive Group',
            ).count(),
            2,
        )
        dashboard = self.client.get(reverse('professional_portal:groups'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, 'Consecutive Group 0')
        self.assertContains(dashboard, 'Consecutive Group 1')

    @patch('apps.professional_portal.views._notify_group_session_published', side_effect=DatabaseError)
    def test_failed_publication_notifications_do_not_leave_a_partial_session_or_server_error(self, notify):
        self.client.force_login(self.facilitator_user)

        response = self.client.post(reverse('professional_portal:groups'), {
            'action': 'create',
            'title': 'Notification Failure Group',
            'description': 'A guided group.',
            'category': 'anxiety_support',
            'starts_at': (timezone.now() + timedelta(days=4)).strftime('%Y-%m-%dT%H:%M'),
            'duration_minutes': '60',
            'capacity': '8',
            'session_format': 'virtual',
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'could not be published')
        self.assertFalse(
            GroupCounsellingSession.objects.filter(title='Notification Failure Group').exists()
        )
        notify.assert_called_once()

    def test_facilitator_can_open_ended_room_and_reschedule_an_unattended_session(self):
        GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
        )
        now = timezone.now()
        self.session.starts_at = now - timedelta(minutes=self.session.duration_minutes + 5)
        self.session.registration_deadline = now - timedelta(days=1)
        self.session.save(update_fields=['starts_at', 'registration_deadline'])
        self.client.force_login(self.facilitator_user)

        room_response = self.client.get(
            reverse('community:group_counselling_room', args=[self.session.id]),
        )
        self.assertEqual(room_response.status_code, 200)
        self.assertContains(room_response, 'Session ended')
        self.assertContains(room_response, 'Reschedule this session')
        self.assertContains(
            self.client.get(reverse('professional_portal:groups')),
            'Open room',
        )

        new_start = timezone.now() + timedelta(days=5)
        response = self.client.post(reverse('professional_portal:groups'), {
            'action': 'reschedule',
            'session_id': self.session.id,
            'starts_at': new_start.strftime('%Y-%m-%dT%H:%M'),
        })

        self.assertRedirects(response, reverse('professional_portal:groups'))
        self.session.refresh_from_db()
        self.assertGreater(self.session.registration_deadline, timezone.now())
        self.assertTrue(self.session.registration_is_open())

    def test_facilitator_cannot_reschedule_after_attendance_is_recorded(self):
        registration = GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
            status='attended',
        )
        original_start = self.session.starts_at
        self.client.force_login(self.facilitator_user)

        response = self.client.post(reverse('professional_portal:groups'), {
            'action': 'reschedule',
            'session_id': self.session.id,
            'starts_at': (timezone.now() + timedelta(days=5)).strftime('%Y-%m-%dT%H:%M'),
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'recorded attendance cannot be rescheduled')
        self.session.refresh_from_db()
        registration.refresh_from_db()
        self.assertEqual(self.session.starts_at, original_start)
        self.assertEqual(registration.status, 'attended')

    def test_group_live_room_is_limited_to_facilitator_and_registered_members(self):
        registration = GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
        )
        self.client.force_login(self.member)
        room_url = reverse('community:group_counselling_room', args=[self.session.id])
        response = self.client.get(room_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Room opens soon')
        self.assertEqual(
            response.context['return_url'],
            reverse('community:group_counselling_detail', args=[self.session.id]),
        )

        outsider = User.objects.create_user(
            username='group-room-outsider',
            email='group-room-outsider@example.test',
            password='safe-test-pass-123',
        )
        outsider_client = self.client_class()
        outsider_client.force_login(outsider)
        self.assertRedirects(
            outsider_client.get(room_url),
            reverse('community:group_counselling_detail', args=[self.session.id]),
        )

        self.client.force_login(self.facilitator_user)
        facilitator_room = self.client.get(room_url)
        self.assertEqual(facilitator_room.status_code, 200)
        self.assertContains(facilitator_room, 'Admit all participants')
        self.assertEqual(
            facilitator_room.context['return_url'],
            reverse('professional_portal:overview'),
        )
        registration.delete()

    @override_settings(
        LIVEKIT_URL='wss://livekit.example.test',
        LIVEKIT_API_KEY='test-api-key',
        LIVEKIT_API_SECRET='test-livekit-api-secret-long-enough-for-hmac-signing',
    )
    def test_livekit_token_requires_registration_and_scheduled_time_window(self):
        self.session.capacity = 2
        self.session.save(update_fields=['capacity'])
        registration = GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
            attendee_name='Counselor-visible Name',
            attendee_email='private@example.test',
            anonymous_to_participants=True,
        )
        second_member = User.objects.create_user(
            username='second_room_member',
            email='second-room-member@example.test',
            password='safe-test-pass-123',
        )
        second_registration = GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=second_member,
        )
        token_url = reverse('community:group_counselling_room_token', args=[self.session.id])
        admit_url = reverse('community:group_counselling_room_admit', args=[self.session.id])
        state_url = reverse('community:group_counselling_room_state', args=[self.session.id])
        self.client.force_login(self.member)
        participant_state = self.client.get(state_url)
        self.assertEqual(participant_state.status_code, 200)
        self.assertFalse(participant_state.json()['admitted'])
        self.assertEqual(participant_state.json()['waiting_participants'], [])
        self.assertNotIn('private@example.test', participant_state.content.decode())
        unadmitted_response = self.client.post(token_url)
        self.assertEqual(unadmitted_response.status_code, 403)
        unauthorized_admission = self.client.post(
            admit_url,
            {'registration_id': registration.id},
        )
        self.assertEqual(unauthorized_admission.status_code, 403)

        self.client.force_login(self.facilitator_user)
        facilitator_state = self.client.get(state_url)
        self.assertEqual(facilitator_state.status_code, 200)
        self.assertEqual(
            {
                participant['registration_id']
                for participant in facilitator_state.json()['waiting_participants']
            },
            {registration.id, second_registration.id},
        )
        waiting_registration = next(
            item
            for item in facilitator_state.json()['waiting_participants']
            if item['registration_id'] == registration.id
        )
        self.assertEqual(waiting_registration['name'], 'Counselor-visible Name')
        self.assertNotIn('email', waiting_registration)
        self.assertNotIn('private@example.test', facilitator_state.content.decode())
        self.assertTrue(waiting_registration['anonymous_to_participants'])
        admitted = self.client.post(
            admit_url,
            {'admit_all': '1'},
        )
        self.assertEqual(admitted.status_code, 200)
        self.assertEqual(admitted.json()['admitted_count'], 2)
        registration.refresh_from_db()
        second_registration.refresh_from_db()
        self.assertIsNotNone(registration.admitted_at)
        self.assertIsNotNone(second_registration.admitted_at)
        self.client.force_login(self.member)

        early_response = self.client.post(token_url)
        self.assertEqual(early_response.status_code, 403)

        self.session.starts_at = timezone.now() + timedelta(minutes=10)
        self.session.save(update_fields=['starts_at'])
        member_room_page = self.client.get(
            reverse('community:group_counselling_room', args=[self.session.id]),
        )
        self.assertEqual(member_room_page.status_code, 200)
        self.assertNotContains(member_room_page, 'displayNameForm')
        self.assertContains(member_room_page, 'anonymous display label')

        token_response = self.client.post(token_url)
        self.assertEqual(token_response.status_code, 200)
        token_data = token_response.json()
        self.assertEqual(token_data['role'], 'participant')
        self.assertEqual(token_data['participant_name'], f'Anonymous participant {registration.id}')
        self.assertEqual(token_data['server_url'], 'wss://livekit.example.test')
        self.assertEqual(len(token_data['token'].split('.')), 3)
        self.assertNotIn('test-api-secret', token_response.content.decode())

        second_client = self.client_class()
        second_client.force_login(second_member)
        second_room_page = second_client.get(
            reverse('community:group_counselling_room', args=[self.session.id]),
        )
        self.assertEqual(second_room_page.status_code, 200)
        self.assertContains(second_room_page, 'displayNameForm')
        self.assertContains(second_room_page, 'Choose a short name to display in the room')
        self.assertEqual(second_client.post(token_url).status_code, 400)
        nickname_response = second_client.post(token_url, {'preferred_name': '  Sam K  '})
        self.assertEqual(nickname_response.status_code, 200)
        self.assertEqual(nickname_response.json()['participant_name'], 'Sam K')
        self.assertNotIn('second-room-member@example.test', nickname_response.content.decode())

        self.client.force_login(self.facilitator_user)
        facilitator_room_page = self.client.get(
            reverse('community:group_counselling_room', args=[self.session.id]),
        )
        self.assertEqual(facilitator_room_page.status_code, 200)
        self.assertNotContains(facilitator_room_page, 'displayNameForm')
        counselor_token_response = self.client.post(
            token_url,
            {'preferred_name': 'Pretend Facilitator Name'},
        )
        self.assertEqual(counselor_token_response.status_code, 200)
        self.assertEqual(
            counselor_token_response.json()['participant_name'],
            self.facilitator.name,
        )

        outsider = User.objects.create_user(
            username='group-token-outsider',
            email='group-token-outsider@example.test',
            password='safe-test-pass-123',
        )
        outsider_client = self.client_class()
        outsider_client.force_login(outsider)
        self.assertEqual(outsider_client.post(token_url).status_code, 403)

    @override_settings(
        LIVEKIT_URL='wss://livekit.example.test',
        LIVEKIT_API_KEY='test-api-key',
        LIVEKIT_API_SECRET='test-livekit-api-secret-long-enough-for-hmac-signing',
    )
    def test_registered_member_cannot_cancel_after_virtual_room_opens(self):
        registration = GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
        )
        self.session.starts_at = timezone.now() + timedelta(minutes=10)
        self.session.save(update_fields=['starts_at'])
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('community:group_counselling_cancel', args=[self.session.id]),
        )

        self.assertRedirects(
            response,
            reverse('community:group_counselling_detail', args=[self.session.id]),
        )
        registration.refresh_from_db()
        self.assertEqual(registration.status, 'registered')

    @override_settings(LIVEKIT_URL='', LIVEKIT_API_KEY='', LIVEKIT_API_SECRET='')
    def test_livekit_token_endpoint_reports_missing_server_configuration(self):
        GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
            admitted_at=timezone.now(),
        )
        self.session.starts_at = timezone.now() + timedelta(minutes=10)
        self.session.save(update_fields=['starts_at'])
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('community:group_counselling_room_token', args=[self.session.id]),
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()['error'],
            'Live video is not configured for this service yet.',
        )

    def test_admin_can_create_group_with_verified_facilitator(self):
        admin = User.objects.create_user(
            username='group_admin',
            email='group-admin@example.test',
            password='safe-test-pass-123',
            role='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(admin)
        response = self.client.post(reverse('professional_portal:groups'), {
            'action': 'create',
            'facilitator_id': self.facilitator.id,
            'title': 'University Wellbeing Group',
            'description': 'A facilitated student support group.',
            'category': 'student_wellbeing',
            'starts_at': (timezone.now() + timedelta(days=4)).strftime('%Y-%m-%dT%H:%M'),
            'duration_minutes': '60',
            'capacity': '10',
            'session_format': 'physical',
            'venue': 'Campus room 2',
        })
        self.assertRedirects(response, reverse('professional_portal:groups'))
        self.assertTrue(GroupCounsellingSession.objects.filter(title='University Wellbeing Group').exists())

    def test_rescheduling_notifies_registered_members_and_resets_reminder(self):
        GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
        )
        self.session.reminder_sent_at = timezone.now()
        self.session.save(update_fields=['reminder_sent_at'])
        new_start = timezone.now() + timedelta(days=5)

        self.client.force_login(self.facilitator_user)
        response = self.client.post(reverse('professional_portal:groups'), {
            'action': 'reschedule',
            'session_id': self.session.id,
            'starts_at': new_start.strftime('%Y-%m-%dT%H:%M'),
        })

        self.assertRedirects(response, reverse('professional_portal:groups'))
        self.session.refresh_from_db()
        self.assertIsNone(self.session.reminder_sent_at)
        expected_start = timezone.make_aware(
            new_start.replace(second=0, microsecond=0).replace(tzinfo=None),
            timezone.get_current_timezone(),
        )
        self.assertEqual(self.session.starts_at, expected_start)
        self.assertTrue(
            Notification.objects.filter(
                user=self.member,
                title__icontains='Group session rescheduled',
            ).exists()
        )

    def test_member_can_view_completed_group_session_history(self):
        self.session.status = 'completed'
        self.session.save(update_fields=['status'])
        GroupCounsellingRegistration.objects.create(
            session=self.session,
            participant=self.member,
            status='attended',
        )

        self.client.force_login(self.member)
        response = self.client.get(
            reverse('community:group_counselling'),
            {'view': 'history'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.session.title)
        self.assertContains(response, 'Attended')


class CommunityOnlineUsersTests(TestCase):
    def setUp(self):
        self.user_one = User.objects.create_user(
            username='serenity_walker',
            email='one@example.test',
            password='safe-test-pass-123',
            display_name='Serenity',
        )
        self.user_two = User.objects.create_user(
            username='calm_horizon',
            email='two@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user_one)

    def test_online_users_lists_all_active_zenalyze_users_with_usernames(self):
        other_client = self.client_class()
        other_client.force_login(self.user_two)
        # user_two browses dashboard (never posted in chat) -> middleware updates last_active
        other_client.get(reverse('wellness:dashboard'))

        api_resp = self.client.get(reverse('community:online_users'))
        self.assertEqual(api_resp.status_code, 200)
        usernames = [u['username'] for u in api_resp.json()['online_users']]
        self.assertIn('serenity_walker', usernames)
        self.assertIn('calm_horizon', usernames)

        chat_page = self.client.get(reverse('community:community_chat'))
        self.assertContains(chat_page, '@serenity_walker')
        self.assertContains(chat_page, '@calm_horizon')
        self.assertContains(chat_page, 'Serenity')


class CommunityChatModerationTests(TestCase):
    def setUp(self):
        self.safe_user = User.objects.create_user(
            username='kind_peer',
            email='kind@example.test',
            password='safe-test-pass-123',
        )
        self.abusive_user = User.objects.create_user(
            username='toxic_peer',
            email='toxic@example.test',
            password='safe-test-pass-123',
        )

    def test_moderation_engine_allows_safe_wellness_messages_and_flags_obfuscated_abuse(self):
        self.assertFalse(analyze_chat_message('Hello everyone, my therapist suggested box breathing!').is_violation)
        self.assertFalse(analyze_chat_message('I am feeling anxious and stressed today.').is_violation)

        self.assertTrue(analyze_chat_message('k!ll y0urself').is_violation)
        self.assertTrue(analyze_chat_message('you are worthless').is_violation)
        self.assertTrue(analyze_chat_message('f u c k you').is_violation)

    def test_suspended_html_navigation_redirects_to_suspension_page(self):
        self.client.force_login(self.abusive_user)
        ChatBlacklist.objects.create(
            user=self.abusive_user,
            reason='Test suspension',
            suspended_until=timezone.now() + timedelta(minutes=30),
        )

        response = self.client.get(
            reverse('community:group_counselling'),
            HTTP_ACCEPT='text/html',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertRedirects(
            response,
            reverse('accounts:suspended'),
            target_status_code=403,
        )

    def test_hate_speech_blacklists_and_kicks_user_out_of_community_chat(self):
        self.client.force_login(self.abusive_user)

        resp = self.client.post(
            reverse('community:send_chat_message'),
            data=json.dumps({'message': 'You are pathetic, go die'}),
            content_type='application/json',
        )

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['status'], 'blacklisted')
        self.assertTrue(resp.json()['kicked'])
        self.assertFalse(CommunityMessage.objects.filter(user=self.abusive_user).exists())
        self.assertTrue(ChatBlacklist.objects.filter(user=self.abusive_user, is_active=True).exists())

        # Subsequent polling & live chat access are blocked
        poll_resp = self.client.get(reverse('community:chat_messages'))
        self.assertEqual(poll_resp.status_code, 403)
        self.assertTrue(poll_resp.json()['kicked'])

        chat_page = self.client.get(reverse('community:community_chat'))
        self.assertRedirects(chat_page, reverse('accounts:suspended'), target_status_code=403)

        # Other users no longer see blacklisted user in online users list
        safe_client = self.client_class()
        safe_client.force_login(self.safe_user)
        online_resp = safe_client.get(reverse('community:online_users'))
        usernames = [u['username'] for u in online_resp.json()['online_users']]
        self.assertIn('kind_peer', usernames)
        self.assertNotIn('toxic_peer', usernames)

    def test_platform_suspension_blocks_dashboard_until_expiry_and_escalates_to_admin_unblock(self):
        self.client.force_login(self.abusive_user)

        # 1st offense (mild profanity -> 30 minutes)
        resp1 = self.client.post(
            reverse('community:send_chat_message'),
            data=json.dumps({'message': 'fuck'}),
            content_type='application/json',
        )
        self.assertEqual(resp1.status_code, 403)
        self.assertFalse(resp1.json()['is_permanent'])
        self.assertEqual(resp1.json()['duration_label'], '30 minutes')

        # Suspended user cannot access dashboard -> redirected to /suspended/
        dash_resp = self.client.get(reverse('wellness:dashboard'))
        self.assertRedirects(dash_resp, reverse('accounts:suspended'), target_status_code=403)

        # Simulate suspension time expiring
        entry = ChatBlacklist.objects.get(user=self.abusive_user)
        entry.suspended_until = timezone.now() - timedelta(minutes=1)
        entry.save(update_fields=['suspended_until'])

        # User can access dashboard again after ban expires
        dash_after_expiry = self.client.get(reverse('wellness:dashboard'))
        self.assertEqual(dash_after_expiry.status_code, 200)

        # 2nd offense (escalated) + 3rd offense -> permanent block pending admin review
        self.client.post(
            reverse('community:send_chat_message'),
            data=json.dumps({'message': 'you are worthless'}),
            content_type='application/json',
        )
        entry.refresh_from_db()
        entry.suspended_until = timezone.now() - timedelta(minutes=1)
        entry.save(update_fields=['suspended_until'])

        resp3 = self.client.post(
            reverse('community:send_chat_message'),
            data=json.dumps({'message': 'go die'}),
            content_type='application/json',
        )
        self.assertEqual(resp3.status_code, 403)
        self.assertTrue(resp3.json()['is_permanent'])
        entry.refresh_from_db()
        self.assertTrue(entry.is_permanent)
        self.assertEqual(entry.offense_count, 3)

        # Dashboard remains blocked until admin unblocks
        self.assertRedirects(
            self.client.get(reverse('wellness:dashboard')),
            reverse('accounts:suspended'),
            target_status_code=403,
        )

        # Admin reviews and unblocks user
        admin_user = User.objects.create_superuser(
            username='mod_admin',
            email='modadmin@example.test',
            password='safe-test-pass-123',
        )
        admin_client = self.client_class()
        admin_client.force_login(admin_user)
        unblock_resp = admin_client.post(reverse('administration:unblock_suspension', args=[entry.id]))
        self.assertRedirects(unblock_resp, reverse('administration:moderation'))

        # Restored user can access dashboard again
        self.assertEqual(self.client.get(reverse('wellness:dashboard')).status_code, 200)


class AnonymousChatTypingIndicatorTests(TestCase):
    def setUp(self):
        self.peer1 = User.objects.create_user(
            username='anon_peer_1',
            email='anon1@example.test',
            password='safe-test-pass-123',
        )
        self.peer2 = User.objects.create_user(
            username='anon_peer_2',
            email='anon2@example.test',
            password='safe-test-pass-123',
        )
        self.session = AnonymousChatSession.objects.create(
            session_code='ANONTEST1',
            participant1=self.peer1,
            participant2=self.peer2,
            status='active',
            topic='Stress',
        )

    def test_typing_indicator_is_visible_to_other_peer_and_clears_on_send(self):
        self.client.force_login(self.peer1)
        type_res = self.client.post(
            reverse('community:typing_anon_chat', args=[self.session.session_code]),
            data=json.dumps({'is_typing': True}),
            content_type='application/json',
        )
        self.assertEqual(type_res.status_code, 200)

        # Peer 2 sees peer_typing=True
        peer2_client = self.client_class()
        peer2_client.force_login(self.peer2)
        poll_res = peer2_client.get(reverse('community:poll_anon_messages', args=[self.session.session_code]))
        self.assertEqual(poll_res.status_code, 200)
        self.assertTrue(poll_res.json()['peer_typing'])

        # Peer 1 does not see their own typing indicator
        self_poll = self.client.get(reverse('community:poll_anon_messages', args=[self.session.session_code]))
        self.assertFalse(self_poll.json()['peer_typing'])

        # Sending message clears Peer 1's typing indicator immediately
        key_url = reverse('community:anon_chat_keys', args=[self.session.session_code])
        first_public_key = base64.b64encode(b'\x04' + b'a' * 64).decode('ascii')
        second_public_key = base64.b64encode(b'\x04' + b'b' * 64).decode('ascii')
        self.client.post(
            key_url,
            data=json.dumps({'public_key': first_public_key}),
            content_type='application/json',
        )
        peer2_client.post(
            key_url,
            data=json.dumps({'public_key': second_public_key}),
            content_type='application/json',
        )
        send_res = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data=json.dumps({'ciphertext': json.dumps({
                'version': 1,
                'iv': base64.b64encode(b'i' * 12).decode('ascii'),
                'ciphertext': base64.b64encode(b'c' * 24).decode('ascii'),
            })}),
            content_type='application/json',
        )
        self.assertEqual(send_res.status_code, 200)
        poll_after = peer2_client.get(reverse('community:poll_anon_messages', args=[self.session.session_code]))
        self.assertFalse(poll_after.json()['peer_typing'])

    def test_database_backed_community_media_upload_and_range_serving(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.peer1)
        photo = SimpleUploadedFile('story.png', b'\x89PNG\r\n\x1a\nfake-image-bytes', content_type='image/png')
        res = self.client.post(reverse('community:create_post'), {
            'title': 'My Calm Walk',
            'content': 'Sharing a peaceful sunset.',
            'category': 'General',
            'media_files': [photo],
        })
        self.assertRedirects(res, reverse('community:community'))

        asset = MediaAsset.objects.order_by('-id').first()
        self.assertIsNotNone(asset)
        self.assertEqual(bytes(asset.file_data), b'\x89PNG\r\n\x1a\nfake-image-bytes')
        self.assertEqual(asset.media_url, f'/community/media/{asset.id}/')

        serve_res = self.client.get(asset.media_url)
        self.assertEqual(serve_res.status_code, 200)
        self.assertEqual(serve_res['Content-Type'], 'image/png')
        self.assertEqual(serve_res.content, b'\x89PNG\r\n\x1a\nfake-image-bytes')

        range_res = self.client.get(asset.media_url, HTTP_RANGE='bytes=0-3')
        self.assertEqual(range_res.status_code, 206)
        self.assertEqual(range_res.content, b'\x89PNG')

