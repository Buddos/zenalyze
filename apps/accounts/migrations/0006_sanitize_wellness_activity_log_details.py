from django.db import migrations


def sanitize_mood_activity_details(apps, schema_editor):
    UserActivityLog = apps.get_model('accounts', 'UserActivityLog')
    manager = UserActivityLog.objects.using(schema_editor.connection.alias)
    manager.filter(action='mood_log').update(
        details='Mood check-in recorded.',
    )
    manager.filter(action='mood_edit').update(
        details='Mood check-in updated.',
    )


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0005_user_supabase_auth_id'),
    ]

    operations = [
        migrations.RunPython(
            sanitize_mood_activity_details,
            migrations.RunPython.noop,
        ),
    ]
