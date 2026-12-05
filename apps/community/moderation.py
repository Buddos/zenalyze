from dataclasses import dataclass
from datetime import timedelta
import re
import unicodedata
from django.utils import timezone


@dataclass(frozen=True)
class ModerationResult:
    is_violation: bool
    category: str = ''
    reason: str = ''
    score: int = 0


_LEET_MAP = str.maketrans({
    '@': 'a',
    '4': 'a',
    '3': 'e',
    '1': 'i',
    '!': 'i',
    '|': 'i',
    '0': 'o',
    '$': 's',
    '5': 's',
    '7': 't',
    '+': 't',
})

# Severe hate speech slurs & dehumanizing terms (matched as normalized whole tokens)
_HATE_SLURS = {
    'nigger', 'nigga', 'niggaz', 'chink', 'spic', 'wetback', 'kike',
    'faggot', 'fag', 'dyke', 'tranny', 'retard', 'retarded',
    'coon', 'darkie', 'raghead', 'towelhead', 'sandnigger',
}

# Direct abusive / harassing profanity
_HARASSMENT_TERMS = {
    'fuck', 'fucker', 'fucking', 'motherfucker', 'bitch', 'bitches',
    'asshole', 'cunt', 'whore', 'slut', 'skank', 'dickhead', 'bastard',
    'shithead', 'dipshit', 'scumbag', 'kys',
}

# Context-aware threat, self-harm encouragement, and targeted abuse patterns
_THREAT_AND_ABUSE_PATTERNS = [
    (
        'self_harm_encouragement',
        'Encouraging self-harm or suicide is strictly prohibited.',
        re.compile(
            r'\b(kill\s+y(?:our)?self|go\s+die|you\s+should\s+die|end\s+your\s+life|'
            r'hang\s+y(?:our)?self|drop\s+dead)\b'
        ),
    ),
    (
        'threats',
        'Threatening violence or physical harm against others is strictly prohibited.',
        re.compile(
            r'\b(i\s+(?:will|am\s+going\s+to|gonna)\s+(?:kill|hurt|harm|stab|shoot|beat|attack)\s+you|'
            r'hope\s+you\s+die|wish\s+you\s+were\s+dead)\b'
        ),
    ),
    (
        'harassment',
        'Targeted harassment, insults, or demeaning abuse is strictly prohibited.',
        re.compile(
            r'\b(you\s+(?:are|r)\s+(?:worthless|trash|garbage|pathetic|disgusting|stupid|an?\s+idiot|ugly|useless)|'
            r'nobody\s+(?:likes|loves|cares\s+about)\s+you|shut\s+the\s+f+u*c*k+\s+up)\b'
        ),
    ),
    (
        'hate_speech',
        'Hate speech or discriminatory attacks are strictly prohibited.',
        re.compile(
            r'\b(all\s+(?:gays|blacks|whites|jews|muslims|christians|immigrants|women|men)\s+'
            r'(?:are\s+(?:trash|scum|evil|inferior|subhuman)|should\s+die))\b'
        ),
    ),
]


def _normalize_text(text: str) -> str:
    nfkc = unicodedata.normalize('NFKC', text or '').lower()
    return nfkc.translate(_LEET_MAP)


def _collapse_repeats(token: str) -> str:
    return re.sub(r'(.)\1{2,}', r'\1\1', token)


def _collapse_single_repeats(token: str) -> str:
    return re.sub(r'(.)\1+', r'\1', token)


def analyze_chat_message(text: str) -> ModerationResult:
    """
    Analyze a Community Chat message for hate speech, slurs, threats, and harassment.
    Uses Unicode normalization, leet-speak decoding, obfuscation stripping, and
    context-aware threat/abuse pattern matching.
    """
    if not text or not text.strip():
        return ModerationResult(is_violation=False)

    normalized = _normalize_text(text)
    cleaned_spaces = re.sub(r'[^a-z0-9\s]', ' ', normalized)
    cleaned_spaces = re.sub(r'\s+', ' ', cleaned_spaces).strip()

    # Check multi-word threat/harassment/hate patterns first
    highest_score = 0
    best_category = ''
    best_reason = ''

    for category, reason, pattern in _THREAT_AND_ABUSE_PATTERNS:
        if pattern.search(cleaned_spaces):
            weight = 98 if category in {'self_harm_encouragement', 'threats'} else 85 if category == 'hate_speech' else 68
            if weight > highest_score:
                highest_score = weight
                best_category = category
                best_reason = reason

    tokens = cleaned_spaces.split()
    slur_hits = 0
    harassment_hits = 0
    for raw_tok in tokens:
        variants = {
            raw_tok,
            _collapse_repeats(raw_tok),
            _collapse_single_repeats(raw_tok),
        }
        if variants & _HATE_SLURS:
            slur_hits += 1
        elif variants & _HARASSMENT_TERMS:
            harassment_hits += 1

    # Detect spaced-out evasion like "f u c k" or "n i g g e r"
    squeezed_sequences = re.findall(r'(?:\b[a-z]\b[\s._*-]*){3,}', normalized)
    for seq in squeezed_sequences:
        squeezed = re.sub(r'[^a-z]', '', seq)
        if squeezed in _HATE_SLURS:
            slur_hits += 1
        elif squeezed in _HARASSMENT_TERMS:
            harassment_hits += 1

    if slur_hits:
        weight = min(100, 82 + (slur_hits - 1) * 10)
        if weight > highest_score:
            highest_score = weight
            best_category = 'hate_speech'
            best_reason = 'Hate speech or discriminatory slurs are not permitted in Community Chat.'
    if harassment_hits:
        weight = min(80, 48 + (harassment_hits - 1) * 12)
        if weight > highest_score:
            highest_score = weight
            best_category = 'harassment'
            best_reason = 'Abusive language or harassment is not permitted in Community Chat.'

    if highest_score > 0:
        return ModerationResult(
            is_violation=True,
            category=best_category,
            reason=best_reason,
            score=highest_score,
        )

    return ModerationResult(is_violation=False)


def calculate_suspension_terms(severity_score: int, category: str, previous_offenses: int = 0):
    """
    Calculate appropriate temporary suspension duration (minutes/hours) or permanent
    block based on hate-speech/harassment severity weight and repeat offenses.
    """
    new_offense_count = max(1, int(previous_offenses) + 1)

    # Consistent/repeat offenders (3+ violations) are permanently blocked pending admin review
    if new_offense_count >= 3:
        return {
            'offense_count': new_offense_count,
            'is_permanent': True,
            'duration_minutes': 0,
            'suspended_until': None,
            'duration_label': 'Permanent (Admin Review Required)',
        }

    if severity_score >= 95 or category in {'self_harm_encouragement', 'threats'}:
        base_minutes = 720  # 12 hours
    elif severity_score >= 80 or category == 'hate_speech':
        base_minutes = 360  # 6 hours
    elif severity_score >= 60:
        base_minutes = 120  # 2 hours
    else:
        base_minutes = 30   # 30 minutes

    multiplier = 2 if new_offense_count == 2 else 1
    duration_minutes = base_minutes * multiplier
    suspended_until = timezone.now() + timedelta(minutes=duration_minutes)

    hours, mins = divmod(duration_minutes, 60)
    if hours and mins:
        label = f'{hours} hour{"s" if hours != 1 else ""} {mins} minute{"s" if mins != 1 else ""}'
    elif hours:
        label = f'{hours} hour{"s" if hours != 1 else ""}'
    else:
        label = f'{mins} minute{"s" if mins != 1 else ""}'

    return {
        'offense_count': new_offense_count,
        'is_permanent': False,
        'duration_minutes': duration_minutes,
        'suspended_until': suspended_until,
        'duration_label': label,
    }
