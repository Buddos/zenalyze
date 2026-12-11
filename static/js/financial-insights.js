(function () {
    const currencySymbols = { KES: 'KSh', USD: '$', EUR: '€' };
    const trendLabels = {
        increasing: 'Recorded expenses increased over the latest comparable months.',
        decreasing: 'Recorded expenses decreased over the latest comparable months.',
        variable: 'Recorded expenses varied over the latest comparable months.',
        insufficient_history: 'There is not enough recorded history to identify a longer-term expense trend.',
    };
    let activeRequest = null;
    let loadedKey = null;
    let loadedPeriodValue = null;
    let loadedEndDate = null;
    let currentData = null;
    let cashFlowChart = null;
    let forecastChart = null;

    function element(id) {
        return document.getElementById(id);
    }

    function setText(id, value) {
        const target = element(id);
        if (target) target.textContent = value == null ? '' : String(value);
    }

    function formatNumber(value, digits = 2) {
        const number = Number(value);
        if (!Number.isFinite(number)) return '—';
        return new Intl.NumberFormat(undefined, {
            minimumFractionDigits: digits,
            maximumFractionDigits: digits,
        }).format(number);
    }

    function formatMoney(value, currency) {
        if (value == null || value === '') return '—';
        return `${currencySymbols[currency] || currency} ${formatNumber(value)}`;
    }

    function formatPercent(value) {
        if (value == null || value === '') return '—';
        return `${formatNumber(value, 1)}%`;
    }

    function chartNumber(value) {
        return value == null ? null : Number(value);
    }

    function setStatus(message, type = 'info') {
        const status = element('financialPageStatus');
        if (!status) return;
        status.className = `alert alert-${type}`;
        status.textContent = message;
        status.hidden = !message;
    }

    function setError(message) {
        const error = element('financialPageError');
        if (!error) return;
        error.textContent = message || '';
        error.hidden = !message;
    }

    function addRow(container, label, value, note = '') {
        const row = document.createElement('div');
        row.className = 'category-row';
        const name = document.createElement('span');
        name.className = 'category-name';
        name.textContent = label;
        const spacer = document.createElement('span');
        const amount = document.createElement('span');
        amount.className = 'category-amount';
        amount.textContent = note ? `${value} · ${note}` : value;
        row.append(name, spacer, amount);
        container.appendChild(row);
    }

    function makeChart(canvasId, oldChart, config) {
        const canvas = element(canvasId);
        if (!canvas || !window.Chart) return null;
        const existing = window.Chart.getChart(canvas);
        if (existing) existing.destroy();
        if (oldChart && oldChart !== existing) oldChart.destroy();
        return new window.Chart(canvas, config);
    }

    function renderCashFlow(data) {
        const months = data.trends?.months || [];
        const canvas = element('cashFlowChart');
        const empty = element('cashFlowEmpty');
        if (!months.length || !months.some(item => item.has_records)) {
            if (cashFlowChart) cashFlowChart.destroy();
            cashFlowChart = null;
            if (canvas) canvas.hidden = true;
            empty.hidden = false;
            empty.textContent = 'No recorded transactions are available to chart for this currency and period.';
            return;
        }

        empty.hidden = true;
        canvas.hidden = false;
        const currency = data.currency;
        const tickFormatter = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
        cashFlowChart = makeChart('cashFlowChart', cashFlowChart, {
            type: 'line',
            data: {
                labels: months.map(item => `${item.label} ${item.year}`),
                datasets: [
                    {
                        label: 'Income',
                        data: months.map(item => item.income),
                        borderColor: '#16815f',
                        backgroundColor: 'rgba(22, 129, 95, 0.12)',
                        tension: 0.25,
                    },
                    {
                        label: 'Expenses',
                        data: months.map(item => item.expenses),
                        borderColor: '#ce6654',
                        backgroundColor: 'rgba(206, 102, 84, 0.1)',
                        tension: 0.25,
                    },
                    {
                        label: 'Savings',
                        data: months.map(item => item.savings),
                        borderColor: '#458b98',
                        backgroundColor: 'rgba(69, 139, 152, 0.1)',
                        tension: 0.25,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { intersect: false, mode: 'index' },
                plugins: { legend: { position: 'bottom' } },
                scales: {
                    y: {
                        beginAtZero: true,
                        ticks: { callback: value => `${currencySymbols[currency] || currency} ${tickFormatter.format(value)}` },
                    },
                },
            },
        });
    }

    function recommendationStorageKey(data) {
        return [
            'zenalyze-financial-insights-v1',
            element('financialInsightsRoot').dataset.userScope,
            data.currency,
            data.summary.month_label,
        ].join(':');
    }

    function getDismissed(key) {
        try {
            const value = JSON.parse(window.localStorage.getItem(key) || '[]');
            return new Set(Array.isArray(value) ? value.filter(item => typeof item === 'string') : []);
        } catch (_error) {
            return new Set();
        }
    }

    function saveDismissed(key, values) {
        try {
            window.localStorage.setItem(key, JSON.stringify([...values]));
            return true;
        } catch (_error) {
            return false;
        }
    }

    function evidenceText(fact, currency) {
        if (!fact) return 'Evidence details are not available.';
        let value = fact.value;
        if (fact.unit === 'amount') value = formatMoney(value, fact.currency || currency);
        else if (fact.unit === 'percent') value = formatPercent(value);
        else if (fact.unit === 'count') value = `${value} recorded`;
        const label = fact.category ? `${fact.category} · ` : '';
        const period = fact.period ? ` · ${fact.period}` : '';
        const estimate = fact.estimated ? ' · estimate' : '';
        return `${label}${fact.kind.replaceAll('_', ' ')}: ${value}${period}${estimate}`;
    }

    function renderRecommendations(data) {
        const container = element('recommendationList');
        const empty = element('recommendationEmpty');
        const clearButton = element('clearDismissedInsights');
        const recommendations = data.recommendations || [];
        const explanation = data.financial_explanation || {};
        const evidenceFacts = new Map((explanation.facts || []).map(fact => [fact.id, fact]));
        const sources = new Map((explanation.recommendations || []).map(source => [
            source.recommendation_index,
            source,
        ]));
        const storageKey = recommendationStorageKey(data);
        const dismissed = getDismissed(storageKey);
        container.replaceChildren();

        recommendations.forEach((item, index) => {
            const source = sources.get(index);
            const fingerprint = source?.insight_id || `recommendation-${index}`;
            if (dismissed.has(fingerprint)) return;

            const card = document.createElement('article');
            card.className = `recommendation ${['warning', 'danger', 'success'].includes(item.tone) ? item.tone : ''}`;
            const heading = document.createElement('div');
            heading.className = 'recommendation-header';
            const title = document.createElement('span');
            title.className = 'recommendation-title';
            title.textContent = item.title || 'Financial insight';
            const dismiss = document.createElement('button');
            dismiss.type = 'button';
            dismiss.className = 'btn btn-sm btn-outline-secondary';
            dismiss.textContent = 'Dismiss';
            dismiss.setAttribute('aria-label', `Dismiss insight: ${item.title || 'Financial insight'}`);
            dismiss.addEventListener('click', () => {
                dismissed.add(fingerprint);
                const persisted = saveDismissed(storageKey, dismissed);
                card.remove();
                if (persisted) clearButton.hidden = false;
                if (!container.childElementCount) {
                    empty.hidden = false;
                    empty.textContent = 'All insights for this period are dismissed.';
                }
                if (!persisted) {
                    setError('This browser could not save dismissed insights. They may return after you reload.');
                }
            });
            heading.append(title, dismiss);
            card.appendChild(heading);

            const detail = document.createElement('p');
            detail.textContent = item.detail || item.what || '';
            card.appendChild(detail);
            if (item.action) {
                const action = document.createElement('p');
                action.className = 'mb-0';
                const label = document.createElement('strong');
                label.textContent = 'Consider: ';
                action.append(label, document.createTextNode(item.action));
                card.appendChild(action);
            }

            const evidence = document.createElement('details');
            evidence.className = 'mt-2';
            const summary = document.createElement('summary');
            summary.textContent = 'View supporting evidence';
            evidence.appendChild(summary);
            const evidenceList = document.createElement('ul');
            evidenceList.className = 'evidence-list';
            (source?.evidence_ids || []).forEach(id => {
                const listItem = document.createElement('li');
                listItem.textContent = evidenceText(evidenceFacts.get(id), data.currency);
                evidenceList.appendChild(listItem);
            });
            if (!evidenceList.childElementCount) {
                const listItem = document.createElement('li');
                listItem.textContent = 'The engine did not return linked evidence for this prompt.';
                evidenceList.appendChild(listItem);
            }
            evidence.appendChild(evidenceList);
            card.appendChild(evidence);
            container.appendChild(card);
        });

        clearButton.hidden = !dismissed.size;
        clearButton.onclick = () => {
            try {
                window.localStorage.removeItem(storageKey);
                renderRecommendations(data);
            } catch (_error) {
                setError('This browser could not clear dismissed insights. Please review its storage settings.');
            }
        };
        if (recommendations.length && !container.childElementCount) {
            empty.hidden = false;
            empty.textContent = 'All insights for this period are dismissed.';
            clearButton.hidden = false;
        } else if (!recommendations.length) {
            empty.hidden = false;
            empty.textContent = 'There are no recommendations for this period yet.';
        } else {
            empty.hidden = true;
        }
    }

    function renderBudgets(data) {
        const rules = data.budgets?.budget_rules || [];
        const container = element('budgetRules');
        const empty = element('budgetEmpty');
        container.replaceChildren();
        if (!rules.length || !data.budgets?.has_income_for_budget) {
            empty.hidden = false;
            empty.textContent = 'Record income to compare your spending with the 50/30/20 planning benchmarks.';
            container.replaceChildren();
            return;
        }
        empty.hidden = true;
        rules.forEach(rule => {
            const row = document.createElement('div');
            row.className = 'category-row';
            const name = document.createElement('span');
            name.className = 'category-name';
            name.textContent = rule.label;
            const meter = document.createElement('span');
            meter.className = 'category-meter';
            meter.setAttribute('role', 'img');
            meter.setAttribute('aria-label', `${formatPercent(rule.raw_pct)} of recorded income`);
            const bar = document.createElement('span');
            bar.style.width = `${rule.actual_pct}%`;
            bar.style.backgroundColor = rule.bar_color;
            meter.appendChild(bar);
            const amount = document.createElement('span');
            amount.className = 'category-amount';
            amount.textContent = `${formatMoney(rule.amount, data.currency)} · ${formatPercent(rule.raw_pct)} of income`;
            row.append(name, meter, amount);
            container.appendChild(row);
        });
    }

    function renderSpending(data) {
        const categories = data.spending?.category_breakdown || [];
        const container = element('spendingCategories');
        const empty = element('spendingEmpty');
        container.replaceChildren();
        if (!categories.length) {
            empty.hidden = false;
            empty.textContent = 'No expenses are recorded for this period and currency.';
            return;
        }
        empty.hidden = true;
        categories.forEach(category => {
            const row = document.createElement('div');
            row.className = 'category-row';
            const name = document.createElement('span');
            name.className = 'category-name';
            name.textContent = category.name;
            const meter = document.createElement('span');
            meter.className = 'category-meter';
            meter.setAttribute('role', 'img');
            meter.setAttribute('aria-label', `${formatPercent(category.percentage)} of expenses`);
            const bar = document.createElement('span');
            bar.style.width = `${category.percentage}%`;
            meter.appendChild(bar);
            const amount = document.createElement('span');
            amount.className = 'category-amount';
            amount.textContent = `${formatMoney(category.amount, data.currency)} · ${formatPercent(category.percentage)}`;
            row.append(name, meter, amount);
            container.appendChild(row);
        });
    }

    function renderComparison(data) {
        const previous = data.cash_flow?.previous_period;
        const current = data.cash_flow?.current_period;
        const container = element('monthlyComparison');
        const empty = element('comparisonEmpty');
        container.replaceChildren();
        if (!previous || !current || !previous.has_entries || !current.has_entries) {
            empty.hidden = false;
            empty.textContent = 'Record transactions in both months to compare monthly cash flow.';
            setText('trendDirection', '');
            return;
        }
        setText('comparisonSubtitle', `Current month compared with ${previous.month}.`);
        addRow(container, `${current.month} income`, formatMoney(current.income, data.currency));
        addRow(container, `${previous.month} income`, formatMoney(previous.income, data.currency));
        addRow(container, `${current.month} expenses`, formatMoney(current.expenses, data.currency));
        addRow(container, `${previous.month} expenses`, formatMoney(previous.expenses, data.currency));
        addRow(container, `${current.month} savings`, formatMoney(current.savings, data.currency));
        addRow(container, `${previous.month} savings`, formatMoney(previous.savings, data.currency));
        empty.hidden = true;
        const change = data.cash_flow.expense_change_pct;
        setText('trendDirection', change == null
            ? trendLabels.insufficient_history
            : `${trendLabels[data.trends?.expense_direction] || trendLabels.variable} Expense change: ${formatPercent(change)}.`);
    }

    function renderAnomalies(data) {
        const container = element('anomalyList');
        const empty = element('anomalyEmpty');
        const alerts = [
            ...(data.anomalies || []).map(item => ({
                title: `${item.category} spending is above its recorded pace`,
                detail: `${item.multiple}× the estimated pace from ${item.baseline_months} prior recorded months.`,
            })),
            ...((data.isolation_forest?.anomalies || []).map(item => ({
                title: `Review unusual ${item.category} expense`,
                detail: `${formatMoney(item.amount, data.currency)} · ${String(item.date || '').slice(0, 10)}. This is a review prompt, not a fraud finding.`,
            }))),
        ];
        container.replaceChildren();
        if (!alerts.length) {
            empty.hidden = false;
            empty.textContent = data.isolation_forest?.status === 'insufficient_data'
                ? `Personalized anomaly detection needs at least ${data.isolation_forest.minimum_training_observations} prior expense entries; ${data.isolation_forest.training_observations} are available.`
                : 'No unusual expense alerts are available for this period.';
            return;
        }
        empty.hidden = true;
        alerts.forEach(alert => {
            const item = document.createElement('article');
            item.className = 'recommendation warning';
            const title = document.createElement('div');
            title.className = 'recommendation-header recommendation-title';
            title.textContent = alert.title;
            const detail = document.createElement('p');
            detail.textContent = alert.detail;
            item.append(title, detail);
            container.appendChild(item);
        });
    }

    function renderForecast(data) {
        const forecast = data.forecast?.statistical_projection;
        const empty = element('forecastEmpty');
        const canvas = element('forecastChart');
        const projections = forecast?.monthly_projections || [];
        const hasProjection = forecast?.status === 'available' && projections.some(item => item.expenses != null);
        if (!hasProjection) {
            if (forecastChart) forecastChart.destroy();
            forecastChart = null;
            canvas.hidden = true;
            empty.hidden = false;
            empty.textContent = 'There is not enough completed monthly history to create a forecast yet.';
            setText('forecastMethod', '');
            setText('forecastUncertainty', 'Forecast uncertainty cannot be evaluated until there is enough completed history.');
            element('forecastAssumptions').replaceChildren();
            return;
        }

        empty.hidden = true;
        canvas.hidden = false;
        const expenseSeries = forecast.series?.expenses || {};
        const method = expenseSeries.selected_method;
        setText(
            'forecastMethod',
            `Expense method: ${method || 'not selected'}. ${expenseSeries.selection_reason || ''}`,
        );
        const methodEvaluation = expenseSeries.evaluation?.[method];
        setText('forecastUncertainty', methodEvaluation?.mae != null && methodEvaluation?.rmse != null
            ? `Historical holdout error: MAE ${formatMoney(methodEvaluation.mae, data.currency)}, RMSE ${formatMoney(methodEvaluation.rmse, data.currency)} across ${methodEvaluation.holdout_months} holdout months. These are retrospective errors, not a confidence interval.`
            : 'There is not enough holdout history to estimate forecast error; uncertainty cannot be quantified from this data.');

        const assumptions = element('forecastAssumptions');
        assumptions.replaceChildren();
        (forecast.assumptions || []).forEach(text => {
            const item = document.createElement('li');
            item.textContent = text;
            assumptions.appendChild(item);
        });

        const tickFormatter = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
        forecastChart = makeChart('forecastChart', forecastChart, {
            type: 'line',
            data: {
                labels: projections.map(item => item.month),
                datasets: [
                    {
                        label: 'Projected expenses',
                        data: projections.map(item => chartNumber(item.expenses)),
                        borderColor: '#2167b1',
                        backgroundColor: 'rgba(33, 103, 177, 0.12)',
                        tension: 0.25,
                        spanGaps: false,
                    },
                    {
                        label: 'Projected net cash flow',
                        data: projections.map(item => chartNumber(item.net_cash_flow)),
                        borderColor: '#458b98',
                        backgroundColor: 'rgba(69, 139, 152, 0.08)',
                        tension: 0.25,
                        spanGaps: false,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { intersect: false, mode: 'index' },
                plugins: { legend: { position: 'bottom' } },
                scales: {
                    y: {
                        ticks: { callback: value => `${currencySymbols[data.currency] || data.currency} ${tickFormatter.format(value)}` },
                    },
                },
            },
        });
    }

    function renderTransactions(data) {
        const rows = data.recent_transactions || [];
        const body = element('transactionsBody');
        const table = element('transactionsTableWrap');
        const empty = element('transactionsEmpty');
        body.replaceChildren();
        if (!rows.length) {
            table.hidden = true;
            empty.hidden = false;
            empty.textContent = 'No recent transactions were returned for this currency.';
            return;
        }
        empty.hidden = true;
        table.hidden = false;
        rows.forEach(transaction => {
            const row = document.createElement('tr');
            const category = document.createElement('td');
            category.textContent = transaction.category;
            const date = document.createElement('td');
            date.textContent = String(transaction.date || '').slice(0, 10);
            const amount = document.createElement('td');
            amount.className = 'text-end fw-semibold';
            const sign = transaction.category === 'Income' ? '+' : transaction.category === 'Savings' ? '↗' : '−';
            amount.textContent = `${sign} ${formatMoney(transaction.amount, data.currency)}`;
            row.append(category, date, amount);
            body.appendChild(row);
        });
    }

    function renderOverview(data) {
        currentData = data;
        const summary = data.summary || {};
        const currency = data.currency;
        setText('financialPeriodLabel', `Financial overview · ${summary.month_label || 'Selected period'}`);
        setText('summaryIncome', formatMoney(summary.income, currency));
        setText('summaryExpenses', formatMoney(summary.expenses, currency));
        setText('summarySavings', formatMoney(summary.savings, currency));
        setText('summaryBalance', formatMoney(summary.available_after_entries, currency));
        setText('summarySavingsRate', `${formatPercent(summary.savings_rate)} of recorded income`);
        const noEntries = !summary.has_current_month_entries;
        const emptyState = element('financialEmptyState');
        emptyState.hidden = !noEntries;
        emptyState.textContent = noEntries
            ? 'There are no transactions recorded for this month in the selected currency. Summary amounts reflect the financial engine response.'
            : '';

        renderCashFlow(data);
        renderRecommendations(data);
        renderBudgets(data);
        renderSpending(data);
        renderComparison(data);
        renderAnomalies(data);
        renderForecast(data);
        renderTransactions(data);
        element('generatedExplanations').replaceChildren();
        setText('explanationStatus', '');
        element('generateExplanation').disabled = false;
    }

    function updatePageUrl(currency, period) {
        const url = new URL(window.location.href);
        url.searchParams.set('currency', currency);
        url.searchParams.set('period', period);
        window.history.replaceState({}, '', url);
    }

    function updatePlannerLink(currency) {
        const root = element('financialInsightsRoot');
        const link = element('financialPlannerLink');
        if (!root || !link) return;
        const url = new URL(root.dataset.plannerUrl, window.location.origin);
        url.searchParams.set('currency', currency);
        link.href = url.toString();
    }

    async function loadOverview() {
        const root = element('financialInsightsRoot');
        const currency = element('insightsCurrency').value;
        const period = element('insightsPeriod').value;
        const endDate = element('insightsPeriod').selectedOptions[0]?.dataset.endDate;
        if (!endDate) {
            setError('Choose a valid reporting period.');
            return;
        }
        const requestKey = `${currency}:${endDate}`;
        if (requestKey === loadedKey && currentData) return;
        if (activeRequest) activeRequest.abort();
        activeRequest = new AbortController();
        const request = activeRequest;
        setError('');
        setStatus('Loading your financial overview…');
        element('financialPageContent').hidden = true;
        updatePageUrl(currency, period);
        updatePlannerLink(currency);
        const url = new URL(root.dataset.overviewUrl, window.location.origin);
        url.searchParams.set('currency', currency);
        url.searchParams.set('end_date', endDate);

        try {
            const response = await fetch(url, {
                credentials: 'same-origin',
                cache: 'no-store',
                signal: request.signal,
                headers: {
                    Accept: 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                },
            });
            if (!response.ok) throw new Error('overview_request_failed');
            const payload = await response.json();
            if (payload.status !== 'success' || !payload.data) throw new Error('overview_response_invalid');
            if (!root.isConnected || activeRequest !== request) return;
            loadedKey = requestKey;
            loadedPeriodValue = period;
            loadedEndDate = endDate;
            renderOverview(payload.data);
            element('financialPageContent').hidden = false;
            setStatus('');
        } catch (error) {
            if (error.name === 'AbortError' || !root.isConnected || activeRequest !== request) return;
            setStatus('');
            setError('Your financial overview could not be loaded. Please try again.');
            if (currentData) {
                element('financialPageContent').hidden = false;
                const previousCurrency = currentData.currency;
                const previousPeriod = currentData.summary.month_label;
                setText('financialPeriodLabel', `Showing previously loaded results · ${previousPeriod}`);
                element('insightsCurrency').value = previousCurrency;
                element('insightsPeriod').value = loadedPeriodValue;
                updatePageUrl(previousCurrency, loadedPeriodValue);
                updatePlannerLink(previousCurrency);
            }
        } finally {
            if (activeRequest === request) activeRequest = null;
        }
    }

    function renderGeneratedExplanation(result) {
        const container = element('generatedExplanations');
        container.replaceChildren();
        const statusText = {
            generated: 'AI explanation generated from verified engine results.',
            disabled: 'The AI provider is disabled; the deterministic engine summary is shown.',
            fallback: 'The AI provider was unavailable or returned an invalid response; the deterministic summary is shown.',
            insufficient_data: 'There is not enough recorded data to explain these insights yet.',
        };
        setText('explanationStatus', statusText[result.status] || 'Explanation results are based on verified engine data.');
        const titles = new Map((currentData.financial_explanation?.recommendations || []).map(item => [
            item.insight_id,
            item.title,
        ]));
        (result.explanations || []).forEach(item => {
            const card = document.createElement('article');
            card.className = 'recommendation';
            const heading = document.createElement('div');
            heading.className = 'recommendation-header';
            heading.textContent = titles.get(item.insight_id) || 'Financial insight';
            const text = document.createElement('p');
            text.textContent = item.text;
            card.append(heading, text);
            container.appendChild(card);
        });
        if (result.answer?.text) {
            const answer = document.createElement('p');
            answer.className = 'small text-secondary mt-2 mb-0';
            answer.textContent = result.answer.text;
            container.appendChild(answer);
        }
    }

    async function generateExplanation() {
        const button = element('generateExplanation');
        if (!currentData || button.disabled) return;
        button.disabled = true;
        setText('explanationStatus', 'Generating a verified explanation…');
        try {
            const csrf = document.querySelector('#financialCsrfForm [name=csrfmiddlewaretoken]')?.value || '';
            const selectedPeriod = element('insightsPeriod').selectedOptions[0];
            const response = await fetch(element('financialInsightsRoot').dataset.explanationUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    Accept: 'application/json',
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrf,
                    'X-Requested-With': 'XMLHttpRequest',
                },
                body: JSON.stringify({
                    currency: currentData.currency,
                    end_date: loadedEndDate || selectedPeriod.dataset.endDate,
                    mode: 'insights',
                }),
            });
            if (!response.ok) throw new Error('explanation_request_failed');
            const payload = await response.json();
            if (payload.status !== 'success' || !payload.data?.explanation) {
                throw new Error('explanation_response_invalid');
            }
            renderGeneratedExplanation(payload.data.explanation);
        } catch (_error) {
            setText('explanationStatus', 'The explanation could not be generated. Your financial overview is unchanged.');
        } finally {
            button.disabled = false;
        }
    }

    function initialize() {
        const root = element('financialInsightsRoot');
        if (!root || root.dataset.initialized === 'true') return;
        root.dataset.initialized = 'true';
        if (activeRequest) activeRequest.abort();
        element('insightsCurrency').addEventListener('change', loadOverview);
        element('insightsPeriod').addEventListener('change', loadOverview);
        element('generateExplanation').addEventListener('click', generateExplanation);
        loadOverview();
    }

    window.initializeFinancialInsights = initialize;
    document.addEventListener('DOMContentLoaded', initialize);
    document.addEventListener('zenalyze:page:loaded', initialize);
    if (document.readyState !== 'loading') initialize();
})();
