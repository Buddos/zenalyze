from django.db import migrations


def remove_default_meditation_notification(apps, schema_editor):
    Notification = apps.get_model('notifications', 'Notification')
    Notification.objects.filter(
        is_global=True,
        title='Weekly Wellness Meditation Live',
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            remove_default_meditation_notification,
            migrations.RunPython.noop,
        ),
    ]
