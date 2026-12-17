# 🧠 Zenalyze — Mental Health & Wellness Platform

<div align="center">

![Zenalyze](https://img.shields.io/badge/Zenalyze-Mental%20Health%20Platform-6C63FF?style=for-the-badge&logo=heart&logoColor=white)
![Django](https://img.shields.io/badge/Django-6.1.1-092E20?style=for-the-badge&logo=django&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white)

**A comprehensive mental health and wellness platform designed to help users track moods, journal their thoughts, access guided exercises, connect with therapists, and engage with a supportive community.**

</div>

---

## 📋 Table of Contents

- [About the Project](#about-the-project)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Supabase Database Setup](#supabase-database-setup)
- [Environment Variables](#environment-variables)
- [Running the Application](#running-the-application)
- [Project Structure](#project-structure)
- [URL Routes](#url-routes)
- [Database Schema](#database-schema)

---

## 🌟 About the Project

Zenalyze is a full-stack **mental health & wellness platform** built with **Django 6** and backed by **Supabase (PostgreSQL)**. It provides an integrated, secure environment for personal wellness tracking.

### Key Goals
- Reduce stigma around mental health through private, secure journaling
- Surface AI-powered insights from mood patterns and emotional data
- Provide guided wellness exercises (meditation, breathing, yoga, stretching)
- Enable safe, moderated community support and peer connections
- Connect users with verified therapists for professional help

---

## ✨ Features

### 🏠 Personal Dashboard
- Daily wellness score & streak tracking
- Mood trend visualization and analytics
- Personalized motivational quotes and daily tips

### 📊 Mood & Journaling
- **Mood Logging** — Rate mood (1–10), track stress & energy levels, tag emotions
- **Journal Entries** — Private journaling with mood tags, gratitude lists, AI suggestions
- **Mood History** — Calendar and list views of historical mood data
- **Analytics** — Weekly/monthly mood patterns, trigger analysis, emotional trends

### 🧘 Wellness Exercises
- 15+ guided exercises: meditation, breathing, yoga, stretching, mindfulness
- Beginner to advanced difficulty levels
- Step-by-step instructions with benefits tracking
- Session history and completion tracking

### 💬 AI Chat Assistant
- Authenticated, user-owned conversations with server-side safety routing
- Deterministic, evidence-linked wellness analysis and recommendations
- Optional OpenAI-compatible provider, disabled until configured and enabled
- Explicit user consent before chat content or relevant structured summaries leave the app
- Crisis support guidance routes users to verified resources; it does not automatically contact a responder

### 👥 Community
- Anonymous and named community posts
- Categorized discussions (anxiety, depression, self-care, relationships, mindfulness)
- Post likes, comments, and moderation system
- Anonymous peer chat sessions
- Professionally facilitated group counselling with scheduled registration

### 🏥 Therapy
- Verified therapist directory with profiles
- Session booking and scheduling
- Review and rating system
- Therapy resource library

### 🛡️ Administration
- Full admin portal with user management
- Content moderation dashboard
- Crisis alert management
- System settings control panel
- Audit logs for all administrative actions

---

## 🛠 Tech Stack

| Layer | Technology |
|:---|:---|
| **Backend Framework** | Django 6.1.1 (Python 3.14) |
| **Primary Database** | Supabase (PostgreSQL 15+) |
| **Local Dev DB** | SQLite (automatic fallback) |
| **ORM** | Django ORM |
| **Authentication** | Django Auth + Custom User Model |

## Wellness AI privacy and deployment

The Wellness AI API is available under `/api/wellness-ai/`. Apply the reviewed Django
migrations with `python manage.py migrate` before enabling the API in a deployed
environment. The analysis engines operate on the signed-in user's structured mood,
stress, emotion, sleep, energy, exercise, and goal-progress records. They do not read
journal text, peer chats, counselling messages, or session notes.
For a release sequence and smoke-test list, see the
[Wellness AI deployment checklist](./WELLNESS_AI_DEPLOYMENT_CHECKLIST.md).

The in-app assistant remains useful with the external language-model provider
disabled: it can route requests to narrowly scoped, deterministic analysis and show
platform help. To configure an optional OpenAI-compatible chat-completions provider,
set `WELLNESS_AI_ENABLED=True`, `WELLNESS_AI_PROVIDER_URL`, `WELLNESS_AI_API_KEY`,
`WELLNESS_AI_MODEL`, and optionally `WELLNESS_AI_TIMEOUT_SECONDS` as server-side
environment variables. Never expose the API key to the browser. Users must explicitly
opt in before their chat messages and relevant structured summaries are sent to the
provider; withdrawing consent stops subsequent external calls. If the provider is
unconfigured, unavailable, or returns an invalid response, the app uses a deterministic
fallback. The deterministic analysis APIs do not depend on the provider.

Users can delete individual conversations, dismiss insights, withdraw consent, or
delete their assistant and insight records from the assistant screen. The deletion
action retains a minimal audit event confirming that deletion occurred. Urgent
conversation language displays crisis guidance and platform resource links; it does
not notify counsellors or emergency services automatically. Review the crisis
workflow with qualified professionals and applicable Kenyan data-protection counsel
before production use. Provider configuration and live service status must be tested
in the actual deployment environment.
| **Image Processing** | Pillow 12.3.0 |
| **DB Driver** | psycopg2-binary |
| **Environment Config** | python-dotenv |
| **DB URL Parsing** | dj-database-url |
| **Group Video Rooms** | LiveKit Cloud (`livekit-api`) |
| **Frontend** | HTML5, Vanilla CSS, JavaScript |
| **Icons** | Bootstrap Icons |

### Group counselling video rooms

Virtual group counselling uses LiveKit for real-time video, audio, screen sharing, and room-only chat. Django issues short-lived access tokens only to the assigned verified facilitator and registered participants during the session window. Set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, and `LIVEKIT_API_SECRET` in the deployment environment; keep the API secret server-side and out of source control. Sessions are not recorded by Zenalyze.

### Vercel deployment

Vercel detects this Django project from `manage.py` and `WSGI_APPLICATION`; it also runs `collectstatic` because `STATIC_ROOT` is configured. A separate `api/index.py` entrypoint or custom static build command is not required.

Before deploying, configure `DJANGO_SECRET_KEY`, `DATABASE_URL` (Supabase PostgreSQL with `sslmode=require`), `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_AUTH_REDIRECT_URL`, `SESSION_NOTE_ENCRYPTION_KEY`, `ANONYMOUS_CHAT_ENCRYPTION_KEY`, and SMTP credentials for Django transactional email. Set `ALLOWED_HOSTS` to the exact production/custom hostnames; Vercel's `VERCEL_URL` is added automatically. Do not use wildcard hosts or wildcard CSRF origins. Production settings fail at startup when required secrets or integrations are missing, and default to HTTPS redirect plus one-year HSTS.

Keep encryption keys stable. If existing therapist notes or anonymous-chat messages were encrypted using the previous Django key, preserve that key as the corresponding encryption key before changing `DJANGO_SECRET_KEY`, or re-encrypt the records first. Changing encryption keys without a data migration makes existing ciphertext unreadable. The example environment file documents every supported setting; do not copy secrets into browser-side variables.

### Email confirmation

Password sign-up, email confirmation, and password recovery use Supabase Auth. Configure Gmail SMTP in the Supabase Dashboard under **Authentication → SMTP Settings** (Gmail host `smtp.gmail.com`, port `587` with STARTTLS, and a Google app password). Set the sender to an address verified for that Gmail account. Keep these SMTP credentials in Supabase; they are not browser-side environment variables.

Set the Vercel server-side variable `SUPABASE_AUTH_REDIRECT_URL` to the deployed callback URL, for example `https://zenalyze-peach.vercel.app/auth/confirm`, and add that exact URL to Supabase **Authentication → URL Configuration → Redirect URLs**. Set the Supabase Site URL to the deployed site and enable email confirmation. The confirmation email template should link to `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=email`; the password-recovery template should use the same callback with `type=recovery&next=/auth/reset-password/`.

This repository is Django, so the callback is a Django route that exchanges the token hash through Supabase Auth's server API. It then establishes the Django session used by the existing application; there is no Next.js SSR middleware in this project. Configure the Google provider in Supabase Auth as well if Google sign-in is enabled.

Other Django transactional messages are separate from Supabase Auth and use Django's SMTP backend. Configure the server-side Vercel variables `GMAIL_USER` and `GMAIL_APP_PASSWORD` (a Google app password, entered without display-only spaces); Django then uses `smtp.gmail.com:587` with STARTTLS. Optional `EMAIL_*` variables can override those defaults, and `DEFAULT_FROM_EMAIL` defaults to the SMTP username. Supabase SMTP settings alone do not configure Django's separate mail backend; production startup fails rather than silently logging transactional email to the console.

Existing Django accounts are linked to Supabase Auth after a successful legacy sign-in when the server-side `SUPABASE_SERVICE_ROLE_KEY` is configured. Keep that key private and never expose it to browser code.



## Shared account data and dashboard refresh

Dashboard pages read their current data from the configured database on each request. To see the same account data across Vercel and other devices, configure them to use the same Supabase `DATABASE_URL`. Open dashboard views check for updates every 30 seconds and update in place without a document reload or address-bar change. A refresh is deferred while a form has unsaved edits, a modal is open, or practice media is playing or paused mid-session. Since the address bar stays fixed by design, browser Back, bookmarks, and copied URLs do not represent the currently selected in-app view.

The bundled breathing-practice videos and thumbnails are served through Django static files so they can be collected for deployment. User-uploaded media still uses `MEDIA_ROOT` and needs persistent object storage in production.



## 📄 License

Distributed under the MIT License.

---

## 📬 Contact

**Bonface Mwongera** — [bonifacemwongera02@gmail.com](mailto:bonifacemwongera02@gmail.com)

---

<div align="center">
Made with ❤️ for mental health awareness
</div>
