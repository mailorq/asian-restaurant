"""what each database role can do, asserted on the database by taking the role on"""

import uuid
from contextlib import contextmanager

import pytest
from django.db import ProgrammingError, connection, transaction

from retrieval.access import GRANTS, INGEST_ROLE, RUNTIME_ROLE, statements

pytestmark = pytest.mark.django_db

DELETE_OLD = "DELETE FROM chat_conversation WHERE last_message_at < now()"
ADD_CONVERSATION = (
    "INSERT INTO chat_conversation (id, subject, mode, created_at, last_message_at) "
    f"VALUES ('{uuid.UUID(int=1)}', 's', 'customer', now(), now() - interval '40 days')"
)
ADD_EXCHANGE = (
    "INSERT INTO chat_exchange (id, conversation_id, question, status, answer, reply, chunk_ids, model, prompt_version, "
    f"input_tokens, output_tokens, latency_ms, created_at) VALUES ('{uuid.UUID(int=2)}', '{uuid.UUID(int=1)}', "
    "'q', '', '', '{}', '[]', '', '', 0, 0, 0, now())"
)


@pytest.fixture(autouse=True)
def _roles():
    with connection.cursor() as cursor:
        for role in GRANTS:
            cursor.execute(f"SELECT FROM pg_roles WHERE rolname = '{role}'")
            if cursor.fetchone() is None:
                cursor.execute(f"CREATE ROLE {role}")
            cursor.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        for statement in statements():
            cursor.execute(statement)


@contextmanager
def _as(role):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(f"SET LOCAL ROLE {role}")
        yield cursor
        cursor.execute("RESET ROLE")


def _refused(role, statement):
    with pytest.raises(ProgrammingError, match="permission denied"), _as(role) as cursor:
        cursor.execute(statement)


def test_the_role_that_answers_cannot_change_what_it_answers_from():
    with _as(RUNTIME_ROLE) as cursor:
        for statement in (
            ADD_CONVERSATION,
            ADD_EXCHANGE,
            "SELECT * FROM retrieval_knowledgechunk",
            "DELETE FROM chat_exchange",
        ):
            cursor.execute(statement)
    for table in ("retrieval_knowledgechunk", "retrieval_dishvector"):
        _refused(RUNTIME_ROLE, f"DELETE FROM {table}")
        _refused(RUNTIME_ROLE, f"TRUNCATE {table}")
    _refused(RUNTIME_ROLE, "DELETE FROM chat_conversation")
    _refused(RUNTIME_ROLE, "CREATE TABLE x (id int)")
    _refused(RUNTIME_ROLE, "SELECT * FROM django_migrations")


def test_the_role_that_removes_conversations_cannot_read_them():
    with connection.cursor() as cursor:
        cursor.execute(ADD_CONVERSATION)
        cursor.execute(ADD_EXCHANGE)
    _refused(INGEST_ROLE, "SELECT question FROM chat_exchange")
    _refused(INGEST_ROLE, "SELECT subject FROM chat_conversation")
    _refused(INGEST_ROLE, "DELETE FROM chat_exchange")
    with _as(INGEST_ROLE) as cursor:
        cursor.execute(DELETE_OLD)
        assert cursor.rowcount == 1
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM chat_exchange")
        assert cursor.fetchone() == (0,)
