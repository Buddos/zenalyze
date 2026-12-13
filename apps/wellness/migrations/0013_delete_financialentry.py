from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('wellness', '0012_remove_journalentry_journal_entries_are_private'),
    ]

    operations = [
        migrations.DeleteModel(
            name='FinancialEntry',
        ),
    ]
