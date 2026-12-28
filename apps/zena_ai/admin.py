from django.contrib import admin

from .models import ZenaAiFeedbackDailyAggregate


@admin.register(ZenaAiFeedbackDailyAggregate)
class ZenaAiFeedbackDailyAggregateAdmin(admin.ModelAdmin):
    list_display = (
        'day',
        'helpful_count',
        'not_helpful_count',
        'not_helpful_too_generic_count',
        'not_helpful_not_relevant_count',
        'not_helpful_unclear_count',
        'not_helpful_inaccurate_count',
    )
    readonly_fields = list_display

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
