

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

Virtual group counselling uses LiveKit for real-time video, audio, screen sharing, and room-only chat. Django issues short-lived access tokens only to the assigned verified facilitator and registered participants during the session window. Sessions are not recorded by Zenalyze.




The Zena AI chat app is bundled into this Django deployment and available from the dashboard sidebar. From `zena-ai-app`, run `npm ci` and `npm run build` before deploying; Vite writes the built app to `static/zena-ai/`, where Django collects it. Set the server-side Vercel variable `ZENA_AI_API_KEY` to a Google AI Studio API key. Optionally set `ZENA_AI_MODEL`; it defaults to `gemini-3.8-flash`. Chat and speech requests use authenticated same-origin Django APIs, so the key is never sent to the browser. For every chat request, Zena AI reads the current dashboard navigation and public Help Center content as its product reference; update those sources with platform changes. During local Vite development, run Django at `http://127.0.0.1:8000`; Vite proxies the Zena API there by default, configurable with `DJANGO_DEV_SERVER`. Anonymous testing is allowed only on local loopback hosts; Vercel deployments and all non-loopback hosts still require sign-in. It does not inspect arbitrary source code, account records, or administrative data.

### Supabase PostgreSQL and migrations

Set `DATABASE_URL` to the PostgreSQL connection URI copied from **Supabase Dashboard → Connect** (the Transaction Pooler, normally port `6543`, with `sslmode=require`). `SUPABASE_URL` is the HTTPS API URL and is not a database connection string. Alternatively, configure all `SUPABASE_DB_HOST`, `SUPABASE_DB_USER`, `SUPABASE_DB_PASSWORD`, `SUPABASE_DB_NAME`, and `SUPABASE_DB_PORT` values from that same project. Run `python check_supabase_connection.py` to verify the configured connection, then `python manage.py migrate` to apply reviewed Django migrations. Configure `DATABASE_URL` separately in Vercel's environment settings; local `.env` values are not deployed.

Keep encryption keys stable. If existing therapist notes or anonymous-chat messages were encrypted using the previous Django key, preserve that key as the corresponding encryption key before changing `DJANGO_SECRET_KEY`, or re-encrypt the records first. Changing encryption keys without a data migration makes existing ciphertext unreadable. The example environment file documents every supported setting; do not copy secrets into browser-side variables.

### Email confirmation

Password sign-up, email confirmation, and password recovery use Supabase Auth. Configure Gmail SMTP in the Supabase Dashboard under **Authentication → SMTP Settings** (Gmail host `smtp.gmail.com`, port `587` with STARTTLS, and a Google app password). Set the sender to an address verified for that Gmail account. Keep these SMTP credentials in Supabase; they are not browser-side environment variables.









## 📄 License

Distributed under the MIT License.

---

## 📬 Contact

**Bonface Mwongera** — [bonifacemwongera02@gmail.com](mailto:bonifacemwongera02@gmail.com)

---

<div align="center">
Made with ❤️ for mental health awareness
</div>
