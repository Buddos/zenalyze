from .models import SystemSetting


DEFAULT_PLATFORM_SETTINGS = {
    'site_name': 'Zenalyze',
    'contact_email': 'support@zenalyze.com',
    'allow_registrations': True,
    'default_motivation': 'affirmation',
    'email_verification_required': True,
}
MOTIVATION_TYPES = {'affirmation', 'mindfulness', 'tip'}


def get_platform_settings():
    stored = dict(
        SystemSetting.objects.filter(
            setting_key__in=(
                'site_name',
                'contact_email',
                'admin_email',
                'allow_registrations',
                'allow_registration',
                'default_motivation',
            ),
        ).values_list('setting_key', 'setting_value')
    )
    allow_registrations = stored.get(
        'allow_registrations',
        stored.get('allow_registration', '1'),
    )
    default_motivation = stored.get(
        'default_motivation',
        DEFAULT_PLATFORM_SETTINGS['default_motivation'],
    )
    if default_motivation not in MOTIVATION_TYPES:
        default_motivation = DEFAULT_PLATFORM_SETTINGS['default_motivation']

    return {
        'site_name': stored.get('site_name') or DEFAULT_PLATFORM_SETTINGS['site_name'],
        'contact_email': (
            stored.get('contact_email')
            or stored.get('admin_email')
            or DEFAULT_PLATFORM_SETTINGS['contact_email']
        ),
        'allow_registrations': allow_registrations != '0',
        'default_motivation': default_motivation,
        'email_verification_required': True,
    }
