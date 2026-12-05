import json
import tempfile

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from datetime import timedelta

from apps.administration.models import ContentModeration
from apps.wellness.models import Exercise, UserExerciseSession

from .models import AnonymousChatSession, AnonymousMessage, ChatBlacklist, CommunityMessage, CommunityPost, MediaAsset, PostMedia
from .moderation import analyze_chat_message


User = get_user_model()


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

    def test_media_post_is_pending_until_moderator_approves(self):
        response = self.client.post(reverse('community:create_post'), {
            'content': 'A visual reflection',
            'media_files': [self.image_upload()],
        })

        post = CommunityPost.objects.get()
        asset = MediaAsset.objects.get()
        moderation = ContentModeration.objects.get(content_id=post.id)
        self.assertRedirects(response, reverse('community:community'))
        self.assertEqual(post.moderation_status, 'pending')
        self.assertEqual(asset.asset_type, 'image')
        self.assertEqual(PostMedia.objects.get(post=post).position, 0)
        self.assertEqual(moderation.status, 'pending')

        feed_response = self.client.get(reverse('community:community'))
        self.assertFalse(feed_response.context['posts'].filter(pk=post.pk).exists())

        moderator = User.objects.create_superuser(
            username='moderator',
            email='moderator@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(moderator)
        self.client.post(reverse('administration:review_moderation', args=[moderation.id, 'approve']))
        post.refresh_from_db()
        self.assertEqual(post.moderation_status, 'visible')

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
            topic='Anxiety & Panic',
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
        self.client.post(reverse('community:match_anon_chat'), {'topic': 'Anxiety & Panic'})
        # Peer 2 searches on same topic -> matched into active session
        peer_client.post(reverse('community:match_anon_chat'), {'topic': 'Anxiety & Panic'})

        active_session = AnonymousChatSession.objects.get(status='active')
        self.assertEqual(active_session.participant1, self.user)
        self.assertEqual(active_session.participant2, self.peer)

        # Polling succeeds (200 OK, not 404/expired) and session stays active
        poll_resp = self.client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(poll_resp.status_code, 200)
        self.assertEqual(poll_resp.json()['session_status'], 'active')

        # Both peers can send and read messages anonymously
        send_resp = self.client.post(
            reverse('community:send_anon_message', args=[active_session.session_code]),
            data=json.dumps({'message': 'Hi, glad we matched.'}),
            content_type='application/json',
        )
        self.assertEqual(send_resp.status_code, 200)

        peer_poll = peer_client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(peer_poll.status_code, 200)
        self.assertEqual(len(peer_poll.json()['messages']), 1)
        self.assertEqual(peer_poll.json()['messages'][0]['text'], 'Hi, glad we matched.')
        self.assertFalse(peer_poll.json()['messages'][0]['is_mine'])

        # Leaving wipes all messages and ends session
        self.client.post(reverse('community:end_anon_chat', args=[active_session.session_code]))
        active_session.refresh_from_db()
        self.assertEqual(active_session.status, 'ended')
        self.assertEqual(AnonymousMessage.objects.filter(session=active_session).count(), 0)

        after_end_poll = peer_client.get(reverse('community:poll_anon_messages', args=[active_session.session_code]))
        self.assertEqual(after_end_poll.json()['session_status'], 'ended')
        self.assertEqual(after_end_poll.json()['messages'], [])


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
        send_res = self.client.post(
            reverse('community:send_anon_message', args=[self.session.session_code]),
            data=json.dumps({'message': 'Hi, I am here to listen.'}),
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

