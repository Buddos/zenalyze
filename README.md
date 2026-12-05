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
- 24/7 AI companion for emotional support
- Sentiment analysis on user messages
- Personalized coping strategy suggestions
- Crisis detection with escalation paths

### 👥 Community
- Anonymous and named community posts
- Categorized discussions (anxiety, depression, self-care, relationships, mindfulness)
- Post likes, comments, and moderation system
- Anonymous peer chat sessions

### 🏥 Therapy
- Verified therapist directory with profiles
- Session booking and scheduling
- Review and rating system
- Therapy resource library

### 💰 Financial Wellness
- Income and expense tracking
- Financial goal setting with mood correlation
- Spending pattern insights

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
| **Image Processing** | Pillow 12.3.0 |
| **DB Driver** | psycopg2-binary |
| **Environment Config** | python-dotenv |
| **DB URL Parsing** | dj-database-url |
| **Frontend** | HTML5, Vanilla CSS, JavaScript |
| **Icons** | Bootstrap Icons |



## Shared account data and dashboard refresh

Dashboard pages read their current data from the configured database on each request. To see the same account data across Vercel and other devices, configure them to use the same Supabase `DATABASE_URL`. Open dashboard views check for updates every 30 seconds and update in place without a document reload or address-bar change. A refresh is deferred while a form has unsaved edits, a modal is open, or practice media is playing or paused mid-session. Since the address bar stays fixed by design, browser Back, bookmarks, and copied URLs do not represent the currently selected in-app view.

The bundled breathing-practice videos and thumbnails are served through Django static files so they can be collected for deployment. User-uploaded media still uses `MEDIA_ROOT` and needs persistent object storage in production.

## ▶️ Running the Application

```bash
# Development server
python manage.py runserver

# Verify all routes are working
python verify_all_routes.py

# Check Supabase connection status
python check_supabase_connection.py

# Seed exercises, system settings, motivations, and notifications
python manage.py seed_from_legacy

# Run Django checks
python manage.py check
```





## 🔐 Security

- Passwords hashed with Django's PBKDF2 + SHA-256
- CSRF protection on all state-changing views
- 30-minute session timeout on inactivity
- All credentials stored in environment variables — never in source code
- Row-Level Security (RLS) can be enabled on Supabase tables for extra protection

---

## 📄 License

Distributed under the MIT License.

---

## 📬 Contact

**Bonface Mwongera** — [bonifacemwongera02@gmail.com](mailto:bonifacemwongera02@gmail.com)

---

<div align="center">
Made with ❤️ for mental health awareness
</div>
