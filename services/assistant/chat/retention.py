import datetime as dt

from django.conf import settings
from django.db import connection
from django.utils import timezone


def delete_old_conversations() -> int:
    """
    plain sql, because the role that runs it may read nothing but the date

    the messages go with their conversation by the foreign key
    """
    before = timezone.now() - dt.timedelta(days=settings.CONVERSATION_DAYS)
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM chat_conversation WHERE last_message_at < %s", [before])
        return cursor.rowcount
