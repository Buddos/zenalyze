from django.db import models


class ZenaAiFeedbackDailyAggregate(models.Model):
    day = models.DateField(unique=True)
    helpful_count = models.PositiveBigIntegerField(default=0)
    not_helpful_count = models.PositiveBigIntegerField(default=0)
    not_helpful_too_generic_count = models.PositiveBigIntegerField(default=0)
    not_helpful_not_relevant_count = models.PositiveBigIntegerField(default=0)
    not_helpful_unclear_count = models.PositiveBigIntegerField(default=0)
    not_helpful_inaccurate_count = models.PositiveBigIntegerField(default=0)

    class Meta:
        db_table = 'zena_ai_feedback_daily_aggregate'
        ordering = ['-day']
        verbose_name = 'Zena AI daily feedback aggregate'
        verbose_name_plural = 'Zena AI daily feedback aggregates'
