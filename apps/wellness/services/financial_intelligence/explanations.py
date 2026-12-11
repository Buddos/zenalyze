import re
from decimal import Decimal, InvalidOperation

from .llm_provider import (
    LLMProviderError,
    configured_financial_explanation_provider,
)


MAX_QUESTION_LENGTH = 500
TEXT_LIMIT = 700
MAX_CATEGORY_FACTS = 6
MAX_EXPLANATION_INSIGHTS = 12
NUMBER_TOKEN = re.compile(r'(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?(?!\w)')
CURRENCY_TOKEN = re.compile(r'\b(?:ksh|kes|usd|eur)\b|[$€£]', re.IGNORECASE)
NUMBER_WORD = re.compile(
    r'\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|'
    r'eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|'
    r'twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|'
    r'million|billion|first|second|third|fourth|fifth|half|quarter)\b',
    re.IGNORECASE,
)
SAFE_CURRENCY_TOKENS = {
    'KES': frozenset({'kes', 'ksh'}),
    'USD': frozenset({'usd', '$'}),
    'EUR': frozenset({'eur', '€'}),
}
SAFE_CATEGORY_LABELS = frozenset({
    'Housing',
    'Food',
    'Transportation',
    'Health',
    'Savings',
    'Entertainment',
    'Other',
})


def _intent_for_question(question):
    if question is None:
        return None
    if not isinstance(question, str) or not question.strip():
        raise ValueError('Enter a financial question.')
    question = question.strip()
    if len(question) > MAX_QUESTION_LENGTH:
        raise ValueError('Financial questions must be 500 characters or fewer.')

    normalized = question.lower()
    if any(term in normalized for term in ('saving', 'saved', 'savings', 'save ')):
        return 'savings'
    if any(term in normalized for term in ('spend', 'expense', 'expenses', 'cost')):
        return 'spending'
    if any(term in normalized for term in ('income', 'earn', 'salary')):
        return 'income'
    if any(term in normalized for term in ('budget', 'needs', 'wants', 'essential')):
        return 'budget'
    if any(term in normalized for term in ('forecast', 'future', 'project')):
        return 'forecast'
    if any(term in normalized for term in ('balance', 'cash flow', 'left over', 'remaining')):
        return 'cash_flow'
    return 'overview'


def _decimal_text(value):
    return str(value) if value is not None else None


def _build_context(analysis, mode, intent):
    currency = analysis.get('currency')
    period = analysis.get('month_label')
    facts = []

    def add_fact(fact_id, kind, value, *, estimated=False, unit='amount'):
        if value is None:
            return
        facts.append({
            'id': fact_id,
            'kind': kind,
            'value': _decimal_text(value),
            'unit': unit,
            'currency': currency,
            'period': period,
            'estimated': estimated,
        })

    if analysis.get('has_current_month_entries'):
        add_fact('F_INCOME', 'recorded_monthly_income', analysis.get('month_income'))
        add_fact('F_EXPENSES', 'recorded_monthly_expenses', analysis.get('month_expenses'))
        add_fact('F_SAVINGS', 'recorded_monthly_savings', analysis.get('month_savings'))
        add_fact('F_REMAINING', 'recorded_income_less_expenses_and_savings', analysis.get('remaining'))
        add_fact(
            'F_SAVINGS_RATE',
            'savings_as_percent_of_recorded_income',
            analysis.get('savings_rate'),
            unit='percent',
        )
        for index, category in enumerate(
            analysis.get('category_breakdown', [])[:MAX_CATEGORY_FACTS],
            start=1,
        ):
            add_fact(
                f'F_CATEGORY_{index}',
                'recorded_expense_category',
                category.get('amount'),
            )
            category_name = category.get('name')
            if category_name in SAFE_CATEGORY_LABELS:
                facts[-1]['category'] = category_name
        add_fact('F_NEEDS', 'recorded_needs_category_expenses', analysis.get('needs_total'))
        add_fact('F_NEEDS_RATE', 'needs_as_percent_of_recorded_income', analysis.get('needs_pct'), unit='percent')
        add_fact('F_WANTS', 'recorded_wants_category_expenses', analysis.get('wants_total'))
        add_fact('F_WANTS_RATE', 'wants_as_percent_of_recorded_income', analysis.get('wants_pct'), unit='percent')
        add_fact(
            'F_BUDGET_BASIS',
            'budget_analysis_basis',
            'illustrative_50_30_20_benchmark_not_a_saved_user_budget',
            unit='basis',
        )
        add_fact(
            'F_PROJECTED_EXPENSES',
            'estimated_month_end_expenses',
            analysis.get('projected_month_expenses'),
            estimated=True,
        )
        add_fact(
            'F_PROJECTED_BALANCE',
            'estimated_month_end_balance',
            analysis.get('estimated_month_end_balance'),
            estimated=True,
        )
        statistical_expense = analysis.get('forecast', {}).get('series', {}).get('expenses', {})
        statistical_savings = analysis.get('forecast', {}).get('series', {}).get('savings', {})
        if statistical_expense.get('predictions'):
            add_fact(
                'F_STATISTICAL_EXPENSE_FORECAST',
                'statistical_next_month_expense_estimate',
                statistical_expense['predictions'][0]['amount'],
                estimated=True,
            )
        if statistical_savings.get('predictions'):
            add_fact(
                'F_STATISTICAL_SAVINGS_FORECAST',
                'statistical_next_month_savings_estimate',
                statistical_savings['predictions'][0]['amount'],
                estimated=True,
            )
        trend_direction = analysis.get('expense_direction')
        if trend_direction and trend_direction != 'insufficient_history':
            add_fact(
                'F_EXPENSE_TREND',
                'recorded_expense_trend_direction',
                trend_direction,
                unit='direction',
            )
        isolation_forest = analysis.get('isolation_forest', {})
        if isolation_forest.get('status') == 'analyzed':
            add_fact(
                'F_UNUSUAL_EXPENSE_COUNT',
                'current_month_unusual_expense_count',
                len(isolation_forest.get('anomalies', [])),
                unit='count',
            )
    else:
        facts.append({
            'id': 'F_DATA_COVERAGE',
            'kind': 'monthly_financial_data_availability',
            'value': 'no_current_month_transactions',
            'unit': 'state',
            'currency': currency,
            'period': period,
            'estimated': False,
        })

    if analysis.get('previous_expenses') or analysis.get('previous_income') or analysis.get('previous_savings'):
        add_fact('F_PREVIOUS_EXPENSES', 'previous_month_recorded_expenses', analysis.get('previous_expenses'))
        add_fact('F_EXPENSE_CHANGE', 'recorded_expense_change_percent', analysis.get('expense_change'), unit='percent')

    insight_sources = []
    for index, recommendation in enumerate(analysis.get('recommendations', []), start=1):
        if len(insight_sources) >= MAX_EXPLANATION_INSIGHTS:
            break
        title = str(recommendation.get('title', ''))
        evidence_ids = _evidence_for_insight(title, facts)
        if not evidence_ids:
            continue
        external_title = title
        if title.lower().startswith('review spending on '):
            external_title = 'Review a high-spend category'
        elif title.lower().startswith('review ') and title.lower().endswith(' spending'):
            external_title = 'Review an unusual spending category'
        insight_sources.append({
            'insight_id': f'I{index}',
            'title': external_title,
            'evidence_ids': evidence_ids,
        })

    intent_fact_ids = _fact_ids_for_intent(intent, facts)
    return {
        'currency': currency,
        'period': period,
        'mode': mode,
        'question_intent': intent,
        'has_current_month_entries': bool(analysis.get('has_current_month_entries')),
        'facts': facts,
        'insights': insight_sources,
        'answer_evidence_ids': intent_fact_ids,
    }


def _evidence_for_insight(title, facts):
    title_lower = title.lower()
    if 'income' in title_lower:
        keys = {'F_INCOME', 'F_EXPENSES'}
    elif 'saving' in title_lower:
        keys = {'F_SAVINGS', 'F_INCOME', 'F_SAVINGS_RATE'}
    elif 'cash flow' in title_lower:
        keys = {'F_INCOME', 'F_EXPENSES', 'F_SAVINGS', 'F_REMAINING'}
    elif 'spending on ' in title_lower:
        keys = {
            fact['id']
            for fact in facts
            if fact.get('kind') == 'recorded_expense_category'
            and fact.get('category', '').lower() in title_lower
        }
    elif 'spending is up' in title_lower or 'expenses are down' in title_lower:
        keys = {'F_EXPENSES', 'F_PREVIOUS_EXPENSES', 'F_EXPENSE_CHANGE'}
    elif 'essentials' in title_lower:
        keys = {'F_NEEDS', 'F_NEEDS_RATE', 'F_INCOME'}
    elif 'discretionary' in title_lower:
        keys = {'F_WANTS', 'F_WANTS_RATE', 'F_INCOME'}
    elif 'pace' in title_lower or 'projected' in title_lower:
        keys = {'F_PROJECTED_EXPENSES', 'F_STATISTICAL_EXPENSE_FORECAST', 'F_INCOME'}
    elif 'unusual' in title_lower:
        keys = {'F_UNUSUAL_EXPENSE_COUNT'}
    elif 'clear picture' in title_lower:
        keys = {'F_DATA_COVERAGE'}
    else:
        keys = {fact['id'] for fact in facts}
    available = {fact['id'] for fact in facts}
    if not keys & available:
        keys = available
    return sorted(keys & available)


def _fact_ids_for_intent(intent, facts):
    if intent is None or intent == 'overview':
        return [fact['id'] for fact in facts]
    relevant = {
        'savings': {'F_SAVINGS', 'F_INCOME', 'F_SAVINGS_RATE'},
        'spending': {'F_EXPENSES'},
        'income': {'F_INCOME'},
        'budget': {'F_NEEDS', 'F_NEEDS_RATE', 'F_WANTS', 'F_WANTS_RATE', 'F_INCOME', 'F_BUDGET_BASIS'},
        'forecast': {'F_PROJECTED_EXPENSES', 'F_PROJECTED_BALANCE', 'F_STATISTICAL_EXPENSE_FORECAST', 'F_STATISTICAL_SAVINGS_FORECAST'},
        'cash_flow': {'F_INCOME', 'F_EXPENSES', 'F_SAVINGS', 'F_REMAINING'},
    }.get(intent, set())
    return [fact['id'] for fact in facts if fact['id'] in relevant]


def _safe_text(value, evidence_ids, facts):
    if not isinstance(value, str):
        raise ValueError('The AI explanation contains invalid text.')
    text = value.strip()
    if not text or len(text) > TEXT_LIMIT or NUMBER_WORD.search(text):
        raise ValueError('The AI explanation contains unsupported financial figures.')
    cited_facts = [fact for fact in facts if fact['id'] in evidence_ids]
    allowed_values = set()
    allowed_percentages = set()
    allowed_currencies = set()
    for fact in cited_facts:
        if fact.get('unit') in {'amount', 'percent', 'count'}:
            try:
                value = Decimal(str(fact['value']))
                allowed_values.add(value)
                if fact.get('unit') == 'percent':
                    allowed_percentages.add(value)
            except (InvalidOperation, TypeError):
                pass
        allowed_currencies.update(SAFE_CURRENCY_TOKENS.get(fact.get('currency'), ()))
    for match in NUMBER_TOKEN.finditer(text):
        token = match.group()
        numeric_text = token.rstrip('%').replace(',', '')
        try:
            value = Decimal(numeric_text)
        except InvalidOperation as exc:
            raise ValueError('The AI explanation contains an invalid figure.') from exc
        if value not in (allowed_percentages if token.endswith('%') else allowed_values):
            raise ValueError('The AI explanation contains an unsupported financial figure.')
    for match in CURRENCY_TOKEN.finditer(text):
        if match.group().lower() not in allowed_currencies:
            raise ValueError('The AI explanation contains an unsupported currency.')
    return text


def _validated_response(response, context):
    if not isinstance(response, dict) or set(response) != {'explanations', 'answer'}:
        raise ValueError('The AI explanation response has an invalid shape.')
    valid_facts = {item['id'] for item in context['facts']}
    valid_insights = {
        item['insight_id']: set(item['evidence_ids'])
        for item in context['insights']
    }
    if not isinstance(response['explanations'], list):
        raise ValueError('The AI explanations must be a list.')

    explanations = []
    seen_insights = set()
    for item in response['explanations']:
        if not isinstance(item, dict) or set(item) != {'insight_id', 'text', 'evidence_ids'}:
            raise ValueError('An AI explanation item has an invalid shape.')
        insight_id = item['insight_id']
        citations = item['evidence_ids']
        if (
            not isinstance(insight_id, str)
            or insight_id not in valid_insights
            or insight_id in seen_insights
            or not isinstance(citations, list)
            or not citations
            or any(not isinstance(citation, str) for citation in citations)
            or any(citation not in valid_insights[insight_id] for citation in citations)
        ):
            raise ValueError('An AI explanation cites unsupported evidence.')
        seen_insights.add(insight_id)
        explanations.append({
            'insight_id': insight_id,
            'text': _safe_text(item['text'], citations, context['facts']),
            'evidence_ids': citations,
        })
    if seen_insights != set(valid_insights):
        raise ValueError('The AI response omitted one or more supported insights.')

    answer = response['answer']
    if not isinstance(answer, dict) or set(answer) != {'text', 'evidence_ids'}:
        raise ValueError('The AI answer has an invalid shape.')
    answer_citations = answer['evidence_ids']
    allowed_answer_citations = set(context['answer_evidence_ids'])
    if (
        not isinstance(answer_citations, list)
        or any(not isinstance(citation, str) for citation in answer_citations)
        or any(citation not in valid_facts or citation not in allowed_answer_citations for citation in answer_citations)
        or not answer_citations
    ):
        raise ValueError('The AI answer cites unsupported evidence.')
    return {
        'explanations': explanations,
        'answer': {
            'text': _safe_text(answer['text'], answer_citations, context['facts']) if answer_citations else '',
            'evidence_ids': answer_citations,
        },
    }


def _fallback_answer(context):
    facts = {fact['id']: fact for fact in context['facts']}
    citations = context['answer_evidence_ids']
    if not citations:
        return {
            'text': 'There is not enough recorded financial information to answer this yet.',
            'evidence_ids': [],
        }

    if not context['has_current_month_entries'] and context['mode'] in {'question', 'monthly_report'}:
        return {
            'text': f'No transactions are recorded for {context["period"]}, so a current monthly summary is not available yet.',
            'evidence_ids': citations,
        }

    if context['mode'] == 'question':
        intent = context['question_intent']
        if intent == 'savings' and {'F_SAVINGS', 'F_SAVINGS_RATE'} <= set(facts):
            text = (
                f"Recorded savings for {context['period']} were {context['currency']} "
                f"{facts['F_SAVINGS']['value']}, or {facts['F_SAVINGS_RATE']['value']}% "
                'of recorded income.'
            )
        elif intent == 'spending' and 'F_EXPENSES' in facts:
            text = (
                f"Recorded expenses for {context['period']} were {context['currency']} "
                f"{facts['F_EXPENSES']['value']}."
            )
        elif intent == 'income' and 'F_INCOME' in facts:
            text = (
                f"Recorded income for {context['period']} was {context['currency']} "
                f"{facts['F_INCOME']['value']}."
            )
        elif intent == 'forecast' and 'F_PROJECTED_EXPENSES' in facts:
            text = (
                f"Recorded-pattern estimates for {context['period']} project expenses of "
                f"{context['currency']} {facts['F_PROJECTED_EXPENSES']['value']}; this is an estimate, not a guarantee."
            )
        elif intent == 'cash_flow' and 'F_REMAINING' in facts:
            text = (
                f"Recorded income less expenses and savings for {context['period']} was "
                f"{context['currency']} {facts['F_REMAINING']['value']}. This is not a bank balance."
            )
        else:
            text = (
                f"The financial engine has verified recorded figures for {context['period']} "
                f"in {context['currency']}. Review the cited metrics for this topic."
            )
        return {'text': text, 'evidence_ids': citations}

    if context['mode'] == 'monthly_report':
        if 'F_INCOME' in facts and 'F_EXPENSES' in facts:
            text = (
                f"For {context['period']}, recorded income was {context['currency']} "
                f"{facts['F_INCOME']['value']} and recorded expenses were {context['currency']} "
                f"{facts['F_EXPENSES']['value']}."
            )
            if 'F_SAVINGS' in facts:
                text += (
                    f" Recorded savings were {context['currency']} "
                    f"{facts['F_SAVINGS']['value']}."
                )
            return {'text': text, 'evidence_ids': citations}

    return {
        'text': (
            f"Your {context['period']} financial overview is based on verified "
            f"{context['currency']} records and the linked engine calculations."
        ),
        'evidence_ids': citations,
    }


class FinancialExplanationService:
    def __init__(self, provider=None):
        self.provider = provider

    def explain(self, analysis, *, question=None, mode='insights'):
        if mode not in {'insights', 'question', 'monthly_report'}:
            raise ValueError('Unsupported financial explanation mode.')
        if mode == 'question' and question is None:
            raise ValueError('A financial question is required.')
        intent = _intent_for_question(question) if mode == 'question' else None
        context = _build_context(analysis, mode, intent)
        provider = self.provider
        status = 'fallback'
        provider_name = 'deterministic'

        if (
            not context['facts']
            or (mode == 'question' and not context['answer_evidence_ids'])
            or (
                not context['has_current_month_entries']
                and mode in {'question', 'monthly_report'}
            )
        ):
            return self._fallback_result(analysis, context, status='insufficient_data')

        try:
            if provider is None and self.provider is not False:
                provider = configured_financial_explanation_provider()
            if provider is None or provider is False:
                return self._fallback_result(analysis, context, status='disabled')
            raw_response = provider.explain(context, mode=mode)
            validated = _validated_response(raw_response, context)
            status = 'generated'
            provider_name = getattr(provider, 'name', 'configured_provider')
        except (LLMProviderError, ValueError):
            return self._fallback_result(analysis, context, status='fallback')

        return {
            'status': status,
            'provider': provider_name,
            'source_of_truth': 'financial_intelligence_engine',
            'currency': context['currency'],
            'period': context['period'],
            'facts': context['facts'],
            'explanations': validated['explanations'],
            'answer': validated['answer'],
            'recommendations': self._recommendation_sources(analysis, context),
            'estimates_note': 'Forecasts and projections are estimates, not guaranteed outcomes.',
        }

    def _fallback_result(self, analysis, context, *, status):
        return {
            'status': status,
            'provider': 'deterministic',
            'source_of_truth': 'financial_intelligence_engine',
            'currency': context['currency'],
            'period': context['period'],
            'facts': context['facts'],
            'explanations': [
                {
                    'insight_id': insight['insight_id'],
                    'text': 'This explanation refers to the verified metrics linked to this insight.',
                    'evidence_ids': insight['evidence_ids'],
                }
                for insight in context['insights']
            ],
            'answer': _fallback_answer(context),
            'recommendations': self._recommendation_sources(analysis, context),
            'estimates_note': 'Forecasts and projections are estimates, not guaranteed outcomes.',
        }

    @staticmethod
    def _recommendation_sources(analysis, context):
        sources = []
        for index, recommendation in enumerate(analysis.get('recommendations', []), start=1):
            evidence_ids = _evidence_for_insight(
                str(recommendation.get('title', '')),
                context['facts'],
            )
            if not evidence_ids:
                continue
            sources.append({
                'insight_id': f'I{index}',
                'recommendation_index': index - 1,
                'title': recommendation['title'],
                'action': recommendation.get('action', ''),
                'evidence_ids': evidence_ids,
            })
        return sources


def explain_financial_analysis(analysis, *, question=None, mode='insights', provider=None):
    return FinancialExplanationService(provider=provider).explain(
        analysis,
        question=question,
        mode=mode,
    )
