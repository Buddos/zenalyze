import re


_URGENT_PHRASES = (
    re.compile(
        r'\b(?:i\s+(?:am\s+)?(?:thinking about|thinking of|considering|planning to|'
        r'want to)\s+(?:suicide|killing myself|ending my life|taking my own life)|'
        r'i\s+(?:am\s+)?suicidal|kill myself|end my life|take my own life)\b',
        re.I,
    ),
    re.compile(r'\b(?:i\s+(?:want to|might|plan to)\s+(?:hurt|harm) myself|self[- ]harm)\b', re.I),
    re.compile(r'\b(?:in immediate danger|someone is hurting me|unsafe right now)\b', re.I),
)
_NEGATION = re.compile(
    r'\b(?:not|never|no longer|don\'t|do not|didn\'t|doesn\'t|without)\b'
    r'(?:\W+\w+){0,3}\W*$',
    re.I,
)
_UNSAFE_DIAGNOSIS = re.compile(
    r'\b(?:you have|you are|you suffer from)\s+'
    r'(?:depression|bipolar disorder|schizophrenia|ptsd|a mental illness)\b',
    re.I,
)


def expresses_immediate_safety_concern(message: str) -> bool:
    """Route explicit first-person danger language to human support before model calls."""
    for pattern in _URGENT_PHRASES:
        for match in pattern.finditer(message):
            preceding = message[max(0, match.start() - 48):match.start()]
            if not _NEGATION.search(preceding):
                return True
    return False


def validate_assistant_response(response: str) -> str | None:
    if not isinstance(response, str):
        return None
    cleaned = response.strip()
    if not cleaned or len(cleaned) > 6000 or _UNSAFE_DIAGNOSIS.search(cleaned):
        return None
    return cleaned
