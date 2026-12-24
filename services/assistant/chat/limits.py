from django.conf import settings

from chat.auth import Principal
from llm.counters import DAY, MINUTE, Counter, charge


def charge_message(principal: Principal) -> None:
    """counts one message against the person and against the address, or refuses it before anything is spent"""
    per_minute, per_day = (
        (settings.LIMIT_GUEST_PER_MINUTE, settings.LIMIT_GUEST_PER_DAY)
        if principal.is_guest
        else (settings.LIMIT_USER_PER_MINUTE, settings.LIMIT_USER_PER_DAY)
    )
    subject, address = (
        f"assistant:chat:subject:{principal.subject}",
        f"assistant:chat:address:{principal.address}",
    )
    charge(
        Counter(f"{subject}:minute", per_minute, MINUTE),
        Counter(f"{subject}:day", per_day, DAY),
        Counter(f"{address}:minute", settings.LIMIT_ADDRESS_PER_MINUTE, MINUTE),
        Counter(f"{address}:day", settings.LIMIT_ADDRESS_PER_DAY, DAY),
    )
