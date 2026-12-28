from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('zena_ai', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='zenaaifeedbackdailyaggregate',
            name='not_helpful_too_generic_count',
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='zenaaifeedbackdailyaggregate',
            name='not_helpful_not_relevant_count',
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='zenaaifeedbackdailyaggregate',
            name='not_helpful_unclear_count',
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='zenaaifeedbackdailyaggregate',
            name='not_helpful_inaccurate_count',
            field=models.PositiveBigIntegerField(default=0),
        ),
    ]
