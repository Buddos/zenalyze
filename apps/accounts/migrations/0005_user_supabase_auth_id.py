from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0004_user_email_verified'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='supabase_auth_id',
            field=models.UUIDField(blank=True, null=True, unique=True),
        ),
    ]
