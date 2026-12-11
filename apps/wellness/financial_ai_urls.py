from django.urls import path

from .financial_ai_api import FinancialAIEndpoint

app_name = 'financial_ai'

urlpatterns = [
    path('overview/', FinancialAIEndpoint.as_view(), {'endpoint': 'overview'}, name='overview'),
    path('summary/', FinancialAIEndpoint.as_view(), {'endpoint': 'summary'}, name='summary'),
    path('trends/', FinancialAIEndpoint.as_view(), {'endpoint': 'trends'}, name='trends'),
    path('budgets/', FinancialAIEndpoint.as_view(), {'endpoint': 'budgets'}, name='budgets'),
    path('budgets/analyze/', FinancialAIEndpoint.as_view(), {'endpoint': 'budgets_analyze'}, name='budgets_analyze'),
    path('spending/analysis/', FinancialAIEndpoint.as_view(), {'endpoint': 'spending_analysis'}, name='spending_analysis'),
    path('spending/comparison/', FinancialAIEndpoint.as_view(), {'endpoint': 'spending_comparison'}, name='spending_comparison'),
    path('spending/anomalies/', FinancialAIEndpoint.as_view(), {'endpoint': 'spending_anomalies'}, name='spending_anomalies'),
    path('forecast/', FinancialAIEndpoint.as_view(), {'endpoint': 'forecast'}, name='forecast'),
    path('insights/', FinancialAIEndpoint.as_view(), {'endpoint': 'insights'}, name='insights'),
    path('insights/generate/', FinancialAIEndpoint.as_view(), {'endpoint': 'insights_generate'}, name='insights_generate'),
    path('reports/monthly/', FinancialAIEndpoint.as_view(), {'endpoint': 'monthly_report'}, name='monthly_report'),
    path('reports/monthly/generate/', FinancialAIEndpoint.as_view(), {'endpoint': 'monthly_report_generate'}, name='monthly_report_generate'),
    path('recommendations/', FinancialAIEndpoint.as_view(), {'endpoint': 'recommendations'}, name='recommendations'),
]
