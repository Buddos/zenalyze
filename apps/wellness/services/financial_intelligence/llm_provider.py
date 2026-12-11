import json
from urllib.parse import urlparse

import requests
from django.conf import settings


MAX_PROVIDER_RESPONSE_BYTES = 32 * 1024


class LLMProviderError(Exception):
    pass


class OpenAICompatibleProvider:
    name = 'openai_compatible'

    def __init__(self, *, base_url, api_key, model, timeout_seconds=8):
        parsed_url = urlparse(base_url)
        local_hosts = {'localhost', '127.0.0.1', '::1'}
        is_local_http = settings.DEBUG and parsed_url.hostname in local_hosts
        if (
            (parsed_url.scheme != 'https' and not is_local_http)
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise LLMProviderError('The configured financial AI provider URL is invalid.')
        if not api_key or not model:
            raise LLMProviderError('The financial AI provider is not fully configured.')
        if not 0.1 <= timeout_seconds <= 30:
            raise LLMProviderError('The financial AI provider timeout is invalid.')

        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    def explain(self, context, *, mode):
        endpoint = (
            self.base_url
            if self.base_url.endswith('/chat/completions')
            else f'{self.base_url}/chat/completions'
        )
        request_body = {
            'model': self.model,
            'temperature': 0,
            'response_format': {'type': 'json_object'},
            'messages': [
                {
                    'role': 'system',
                    'content': (
                        'You explain verified financial analysis in plain language. '
                        'Use only facts and insight identifiers in the supplied JSON. '
                        'Do not calculate or invent any monetary amounts, percentages, dates, '
                        'balances, transactions, or personal details. Do not suggest executing '
                        'a transaction. Return only JSON with exactly these keys: '
                        '{"explanations":[{"insight_id":"...","text":"...","evidence_ids":["..."]}],'
                        '"answer":{"text":"...","evidence_ids":["..."]}}. '
                        'Cite supplied evidence IDs for every explanation. Use a numeric value only '
                        'when it exactly matches a value in the cited evidence; do not calculate or '
                        'spell out numbers. Use only a currency shown in cited evidence.'
                    ),
                },
                {
                    'role': 'user',
                    'content': json.dumps(
                        {'mode': mode, 'context': context},
                        ensure_ascii=True,
                        separators=(',', ':'),
                    ),
                },
            ],
        }
        try:
            response = requests.post(
                endpoint,
                headers={
                    'Authorization': f'Bearer {self.api_key}',
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                },
                json=request_body,
                timeout=(3, self.timeout_seconds),
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException as exc:
            raise LLMProviderError('The financial AI provider is unavailable.') from exc

        try:
            if response.status_code < 200 or response.status_code >= 300:
                raise LLMProviderError('The financial AI provider returned an error.')
            response_bytes = bytearray()
            try:
                for chunk in response.iter_content(chunk_size=4096):
                    response_bytes.extend(chunk)
                    if len(response_bytes) > MAX_PROVIDER_RESPONSE_BYTES:
                        raise LLMProviderError('The financial AI provider response was too large.')
            except requests.RequestException as exc:
                raise LLMProviderError('The financial AI provider is unavailable.') from exc
            try:
                provider_payload = json.loads(response_bytes)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise LLMProviderError('The financial AI provider returned invalid JSON.') from exc
        finally:
            response.close()

        try:
            content = provider_payload['choices'][0]['message']['content']
            if not isinstance(content, str):
                raise TypeError
            return json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise LLMProviderError('The financial AI provider response was malformed.') from exc


def configured_financial_explanation_provider():
    provider_name = getattr(settings, 'FINANCIAL_AI_PROVIDER', 'disabled').strip().lower()
    if provider_name in {'', 'disabled', 'none'}:
        return None
    if provider_name != 'openai_compatible':
        raise LLMProviderError('The configured financial AI provider is unsupported.')

    try:
        timeout_seconds = float(getattr(settings, 'FINANCIAL_AI_TIMEOUT_SECONDS', '8'))
    except (TypeError, ValueError) as exc:
        raise LLMProviderError('The financial AI provider timeout is invalid.') from exc

    return OpenAICompatibleProvider(
        base_url=getattr(settings, 'FINANCIAL_AI_BASE_URL', '').strip(),
        api_key=getattr(settings, 'FINANCIAL_AI_API_KEY', '').strip(),
        model=getattr(settings, 'FINANCIAL_AI_MODEL', '').strip(),
        timeout_seconds=timeout_seconds,
    )
