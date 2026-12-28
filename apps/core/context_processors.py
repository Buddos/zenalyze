from functools import lru_cache
from django.core.cache import cache
from apps.administration.platform_settings import get_platform_settings


@lru_cache(maxsize=4)
def get_theme_css(theme='light'):
    shared = {
        '--sidebar-bg': '#0f172a',
        '--sidebar-text': '#94a3b8',
        '--sidebar-text-hover': '#e2e8f0',
        '--sidebar-active-bg': 'rgba(102,126,234,0.15)',
        '--sidebar-active-text': '#a5b4fc',
        '--sidebar-border': 'rgba(255,255,255,0.06)',
        '--radius-sm': '8px',
        '--radius': '14px',
        '--radius-lg': '20px',
        '--transition': 'all 0.25s cubic-bezier(0.4, 0, 0.2, 1)',
    }

    themes = {
        'light': {
            '--bg-primary': '#f8fafc',
            '--bg-secondary': '#ffffff',
            '--text-primary': '#1e293b',
            '--text-secondary': '#64748b',
            '--text-muted': '#94a3b8',
            '--border-color': '#e2e8f0',
            '--card-bg': '#ffffff',
            '--navbar-bg': '#ffffff',
            '--link-color': '#667eea',
            '--link-hover': '#764ba2',
            '--link-active': '#5a52d5',
            '--success-bg': '#ecfdf5',
            '--success-text': '#065f46',
            '--success-border': '#a7f3d0',
            '--danger-bg': '#fef2f2',
            '--danger-text': '#991b1b',
            '--danger-border': '#fecaca',
            '--warning-bg': '#fffbeb',
            '--warning-text': '#92400e',
            '--warning-border': '#fde68a',
            '--info-bg': '#eff6ff',
            '--info-text': '#1e40af',
            '--info-border': '#bfdbfe',
            '--hover-bg': '#f1f5f9',
            '--shadow-sm': '0 1px 3px rgba(0,0,0,0.06)',
            '--shadow-md': '0 4px 15px rgba(0,0,0,0.08)',
            '--shadow-lg': '0 10px 30px rgba(0,0,0,0.12)',
            '--input-bg': '#ffffff',
            '--input-border': '#e2e8f0',
            '--input-focus': '#667eea',
            '--modal-overlay': 'rgba(0,0,0,0.5)',
        },
        'dark': {
            '--bg-primary': '#0f172a',
            '--bg-secondary': '#1e293b',
            '--text-primary': '#f1f5f9',
            '--text-secondary': '#94a3b8',
            '--text-muted': '#64748b',
            '--border-color': '#334155',
            '--card-bg': '#1e293b',
            '--navbar-bg': '#1e293b',
            '--link-color': '#818cf8',
            '--link-hover': '#a78bfa',
            '--link-active': '#6366f1',
            '--success-bg': '#064e3b',
            '--success-text': '#6ee7b7',
            '--success-border': '#065f46',
            '--danger-bg': '#7f1d1d',
            '--danger-text': '#fca5a5',
            '--danger-border': '#991b1b',
            '--warning-bg': '#78350f',
            '--warning-text': '#fde68a',
            '--warning-border': '#92400e',
            '--info-bg': '#1e3a8a',
            '--info-text': '#93c5fd',
            '--info-border': '#1e40af',
            '--hover-bg': '#1e293b',
            '--shadow-sm': '0 1px 3px rgba(0,0,0,0.3)',
            '--shadow-md': '0 4px 15px rgba(0,0,0,0.4)',
            '--shadow-lg': '0 10px 30px rgba(0,0,0,0.5)',
            '--input-bg': '#1e293b',
            '--input-border': '#334155',
            '--input-focus': '#818cf8',
            '--modal-overlay': 'rgba(0,0,0,0.7)',
        },
        'auto': {
            '--bg-primary': '#f8fafc',
            '--bg-secondary': '#ffffff',
            '--text-primary': '#1e293b',
            '--text-secondary': '#64748b',
            '--text-muted': '#94a3b8',
            '--border-color': '#e2e8f0',
            '--card-bg': '#ffffff',
            '--navbar-bg': '#ffffff',
            '--link-color': '#667eea',
            '--link-hover': '#764ba2',
            '--link-active': '#5a52d5',
            '--success-bg': '#ecfdf5',
            '--success-text': '#065f46',
            '--success-border': '#a7f3d0',
            '--danger-bg': '#fef2f2',
            '--danger-text': '#991b1b',
            '--danger-border': '#fecaca',
            '--warning-bg': '#fffbeb',
            '--warning-text': '#92400e',
            '--warning-border': '#fde68a',
            '--info-bg': '#eff6ff',
            '--info-text': '#1e40af',
            '--info-border': '#bfdbfe',
            '--hover-bg': '#f1f5f9',
            '--shadow-sm': '0 1px 3px rgba(0,0,0,0.06)',
            '--shadow-md': '0 4px 15px rgba(0,0,0,0.08)',
            '--shadow-lg': '0 10px 30px rgba(0,0,0,0.12)',
            '--input-bg': '#ffffff',
            '--input-border': '#e2e8f0',
            '--input-focus': '#667eea',
            '--modal-overlay': 'rgba(0,0,0,0.5)',
        }
    }

    selected_theme = theme if theme in themes else 'light'
    vars_dict = {**shared, **themes[selected_theme]}
    
    lines = [":root {"]
    for k, v in vars_dict.items():
        lines.append(f"    {k}: {v};")
    lines.append("}")
    
    # Explicit rules for light theme
    lines.append(":root[data-theme=\"light\"], html[data-theme=\"light\"] {")
    for k, v in themes['light'].items():
        lines.append(f"    {k}: {v};")
    lines.append("}")

    # Explicit rules for dark theme
    lines.append(":root[data-theme=\"dark\"], html[data-theme=\"dark\"] {")
    for k, v in themes['dark'].items():
        lines.append(f"    {k}: {v};")
    lines.append("}")

    # Explicit rules for auto theme matching system prefers-color-scheme
    lines.append("@media (prefers-color-scheme: dark) {")
    lines.append("    :root[data-theme=\"auto\"], html[data-theme=\"auto\"] {")
    for k, v in themes['dark'].items():
        lines.append(f"        {k}: {v};")
    lines.append("    }")
    lines.append("}")

    lines.append("@media (prefers-color-scheme: light) {")
    lines.append("    :root[data-theme=\"auto\"], html[data-theme=\"auto\"] {")
    for k, v in themes['light'].items():
        lines.append(f"        {k}: {v};")
    lines.append("    }")
    lines.append("}")

    # Component styling rules for dark mode
    dark_component_styles = """
html[data-theme="dark"] body,
html[data-theme="dark"] .main-content {
    background-color: var(--bg-primary);
    color: var(--text-primary);
}
html[data-theme="dark"] {
    color-scheme: dark;
}
html[data-theme="dark"] .card {
    background-color: var(--card-bg) !important;
    border-color: var(--border-color) !important;
    color: var(--text-primary);
}
html[data-theme="dark"] .dropdown-menu {
    background-color: var(--card-bg) !important;
    border-color: var(--border-color) !important;
    box-shadow: var(--shadow-lg);
}
html[data-theme="dark"] .dropdown-item {
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .dropdown-item:hover,
html[data-theme="dark"] .dropdown-item:focus {
    background-color: var(--hover-bg) !important;
    color: var(--link-color) !important;
}
html[data-theme="dark"] .dropdown-item.active {
    background-color: rgba(102, 126, 234, 0.2) !important;
    color: var(--link-color) !important;
}
html[data-theme="dark"] .dropdown-header {
    color: var(--text-muted) !important;
}
html[data-theme="dark"] .form-control,
html[data-theme="dark"] .form-select {
    background-color: var(--input-bg) !important;
    border-color: var(--input-border) !important;
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .form-control:focus,
html[data-theme="dark"] .form-select:focus {
    background-color: var(--input-bg) !important;
    border-color: var(--input-focus) !important;
    color: var(--text-primary) !important;
    box-shadow: 0 0 0 0.25rem rgba(129, 140, 248, 0.25) !important;
}
html[data-theme="dark"] .form-control::placeholder {
    color: var(--text-secondary) !important;
    opacity: 1;
}
html[data-theme="dark"] .table {
    color: var(--text-primary) !important;
    border-color: var(--border-color) !important;
}
html[data-theme="dark"] .table > :not(caption) > * > * {
    background-color: transparent !important;
    color: var(--text-primary) !important;
    border-color: var(--border-color) !important;
}
html[data-theme="dark"] .modal-content {
    background-color: var(--card-bg) !important;
    border-color: var(--border-color) !important;
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .text-dark {
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .text-primary {
    color: var(--link-color) !important;
}
html[data-theme="dark"] .text-secondary,
html[data-theme="dark"] .text-muted,
html[data-theme="dark"] .text-body-secondary {
    color: var(--text-secondary) !important;
}
html[data-theme="dark"] .text-success {
    color: var(--success-text) !important;
}
html[data-theme="dark"] .text-danger {
    color: var(--danger-text) !important;
}
html[data-theme="dark"] .text-warning {
    color: var(--warning-text) !important;
}
html[data-theme="dark"] .text-info {
    color: var(--info-text) !important;
}
html[data-theme="dark"] .bg-white {
    background-color: var(--card-bg) !important;
}
html[data-theme="dark"] .bg-light {
    background-color: var(--hover-bg) !important;
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .bg-body-tertiary {
    background-color: var(--hover-bg) !important;
    color: var(--text-primary) !important;
}
html[data-theme="dark"] .btn-close {
    filter: invert(1) grayscale(100%) brightness(200%);
}
html[data-theme="dark"] .border {
    border-color: var(--border-color) !important;
}
html[data-theme="dark"] .border-bottom {
    border-color: var(--border-color) !important;
}
html[data-theme="dark"] .border-top {
    border-color: var(--border-color) !important;
}
@media (prefers-color-scheme: dark) {
    html[data-theme="auto"] {
        color-scheme: dark;
    }
    html[data-theme="auto"] body,
    html[data-theme="auto"] .main-content {
        background-color: var(--bg-primary);
        color: var(--text-primary);
    }
    html[data-theme="auto"] .card {
        background-color: var(--card-bg) !important;
        border-color: var(--border-color) !important;
        color: var(--text-primary);
    }
    html[data-theme="auto"] .dropdown-menu {
        background-color: var(--card-bg) !important;
        border-color: var(--border-color) !important;
        box-shadow: var(--shadow-lg);
    }
    html[data-theme="auto"] .dropdown-item {
        color: var(--text-primary) !important;
    }
    html[data-theme="auto"] .dropdown-item:hover,
    html[data-theme="auto"] .dropdown-item:focus {
        background-color: var(--hover-bg) !important;
        color: var(--link-color) !important;
    }
    html[data-theme="auto"] .dropdown-item.active {
        background-color: rgba(102, 126, 234, 0.2) !important;
        color: var(--link-color) !important;
    }
    html[data-theme="auto"] .form-control,
    html[data-theme="auto"] .form-select {
        background-color: var(--input-bg) !important;
        border-color: var(--input-border) !important;
        color: var(--text-primary) !important;
    }
    html[data-theme="auto"] .form-control::placeholder {
        color: var(--text-secondary) !important;
        opacity: 1;
    }
    html[data-theme="auto"] .table {
        color: var(--text-primary) !important;
        border-color: var(--border-color) !important;
    }
    html[data-theme="auto"] .table > :not(caption) > * > * {
        background-color: transparent !important;
        color: var(--text-primary) !important;
        border-color: var(--border-color) !important;
    }
    html[data-theme="auto"] .text-dark {
        color: var(--text-primary) !important;
    }
    html[data-theme="auto"] .text-primary {
        color: var(--link-color) !important;
    }
    html[data-theme="auto"] .text-secondary,
    html[data-theme="auto"] .text-muted,
    html[data-theme="auto"] .text-body-secondary {
        color: var(--text-secondary) !important;
    }
    html[data-theme="auto"] .text-success {
        color: var(--success-text) !important;
    }
    html[data-theme="auto"] .text-danger {
        color: var(--danger-text) !important;
    }
    html[data-theme="auto"] .text-warning {
        color: var(--warning-text) !important;
    }
    html[data-theme="auto"] .text-info {
        color: var(--info-text) !important;
    }
    html[data-theme="auto"] .bg-white {
        background-color: var(--card-bg) !important;
    }
    html[data-theme="auto"] .bg-light,
    html[data-theme="auto"] .bg-body-tertiary {
        background-color: var(--hover-bg) !important;
        color: var(--text-primary) !important;
    }
    html[data-theme="auto"] .modal-content {
        background-color: var(--card-bg) !important;
        border-color: var(--border-color) !important;
        color: var(--text-primary) !important;
    }
    html[data-theme="auto"] .btn-close {
        filter: invert(1) grayscale(100%) brightness(200%);
    }
}
"""
    lines.append(dark_component_styles)
    return "\n".join(lines)


def theme_context(request):
    platform_settings = get_platform_settings()
    theme = None
    if 'user_theme' in request.session:
        theme = request.session['user_theme']
    elif request.user.is_authenticated:
        try:
            if hasattr(request.user, 'settings') and request.user.settings.theme:
                theme = request.user.settings.theme
                request.session['user_theme'] = theme
        except Exception:
            pass

    if not theme and 'user_theme' in request.COOKIES:
        theme = request.COOKIES['user_theme']
    if not theme and 'theme' in request.COOKIES:
        theme = request.COOKIES['theme']

    if theme not in ['light', 'dark', 'auto']:
        theme = 'light'

    calm_colors = {
        'primary': '#5D8AA8',
        'secondary': '#7FB685',
        'accent': '#B8B8D1',
        'light': '#F8F9FA',
        'dark': '#2C3E50',
        'text': '#34495E',
        'text_light': '#7F8C8D',
    }

    user_stats = {'mood_count': 0, 'exercise_count': 0}
    community_stats = {'total_posts': 0}
    if request.user.is_authenticated:
        user_stats_key = f'ctx_user_stats_{request.user.pk}'
        cached_user_stats = cache.get(user_stats_key)
        if cached_user_stats is not None:
            user_stats = cached_user_stats
        else:
            try:
                from apps.wellness.models import MoodEntry, UserExerciseSession
                user_stats = {
                    'mood_count': MoodEntry.objects.filter(user=request.user).count(),
                    'exercise_count': UserExerciseSession.objects.filter(user=request.user).count(),
                }
                cache.set(user_stats_key, user_stats, 25)
            except Exception:
                pass

        cached_comm_stats = cache.get('ctx_community_stats')
        if cached_comm_stats is not None:
            community_stats = cached_comm_stats
        else:
            try:
                from apps.community.models import CommunityPost
                community_stats = {
                    'total_posts': CommunityPost.objects.filter(status='active', moderation_status='visible').count(),
                }
                cache.set('ctx_community_stats', community_stats, 60)
            except Exception:
                pass

    return {
        'current_theme': theme,
        'theme_css': get_theme_css(theme),
        'calm_colors': calm_colors,
        'SITE_NAME': platform_settings['site_name'],
        'SITE_CONTACT_EMAIL': platform_settings['contact_email'],
        'user_stats': user_stats,
        'community_stats': community_stats,
    }
