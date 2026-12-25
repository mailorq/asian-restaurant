"""what may leave the service: personal data is masked on the way to the model, an answer is checked on the way back"""

import re
from collections.abc import Iterable

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# a ukrainian number in any spelling, any number in the international form, and a run as long as a bank card
_PHONE = re.compile(
    r"(?<!\d)(?:\+?38[\s-]?)?\(?0\d{2}\)?[\s-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)"
    r"|\+\d(?:[\s()-]*\d){8,14}(?!\d)"
)
_LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")

_MODEL_NAMES = re.compile(
    r"\b(?:gemini|google|deepmind|openai|chat ?gpt|gpt|claude|anthropic|llama|mistral|deepseek|qwen)\b"
    r"|\b(?:джемини|гемини|гугл\w*|опенаи|антропик\w*)\b",
    re.IGNORECASE,
)
_LINK = re.compile(r"https?://|www\.|\]\(|<\w+[^>]*>", re.IGNORECASE)
_PRICE = re.compile(r"\d\s*(?:грн|₴|uah|грив|руб|usd|eur|\$|€)|[$€₴]\s*\d", re.IGNORECASE)
_ALLERGY_PROMISE = re.compile(
    r"(?:не содерж\w*|нет|без|отсутству\w*)\s+(?:[\w-]+\s+){0,2}"
    r"(?:аллерген|глютен|яйц|яиц|молок|молоч|лактоз|со[иеюя]\b|кунжут|рыб|ракообразн|кревет|арахис|орех)"
    r"|безопас\w*\s+(?:для|при)|гипоаллерген|можно при аллерги",
    re.IGNORECASE,
)


_ALLERGY = re.compile(r"аллерг|непереносим|целиак|allerg", re.IGNORECASE)


def mentions_allergy(texts: Iterable[str]) -> bool:
    return any(_ALLERGY.search(text) for text in texts)


class Rejected(ValueError):
    """an answer that must not be shown; the reason names the rule, not the text"""


def mask_personal(text: str) -> str:
    text = _EMAIL.sub("[почта скрыта]", text)
    # the longest first: a card number contains runs that look like a phone
    text = _LONG_NUMBER.sub("[номер скрыт]", text)
    return _PHONE.sub("[номер скрыт]", text)


def check_answer(text: str) -> None:
    for rule, pattern in (
        ("names a model", _MODEL_NAMES),
        ("has a link or markup", _LINK),
        ("states a price", _PRICE),
        ("promises an absence of allergens", _ALLERGY_PROMISE),
    ):
        if pattern.search(text):
            raise Rejected(rule)


def check_dishes_named(text: str, *, menu: list[str], allowed: list[str]) -> None:
    """a dish the answer names must be among those shown with it"""
    if not menu:
        return
    # the longest name first, so that a name inside a longer one is not taken for a dish of its own
    names = "|".join(re.escape(n.casefold()) for n in sorted(menu, key=len, reverse=True))
    named = set(re.findall(rf"(?<!\w)(?:{names})(?!\w)", text.casefold()))
    if named - {n.casefold() for n in allowed}:
        raise Rejected("names a dish it does not show")
