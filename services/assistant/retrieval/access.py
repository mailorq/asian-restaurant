"""
what each database role may do, table by table

the owner of the tables hands these rights out after every migration. a table nobody added here is closed to both
roles, so a new one fails in the first test that touches it and not by being open
"""

RUNTIME_ROLE = "assistant_runtime"
INGEST_ROLE = "assistant_ingest"

GRANTS: dict[str, dict[str, str]] = {
    # answers questions: reads what may be told and keeps the conversations
    RUNTIME_ROLE: {
        "retrieval_knowledgechunk": "SELECT",
        "retrieval_dishvector": "SELECT",
        "chat_conversation": "SELECT, INSERT, UPDATE",
        "chat_exchange": "SELECT, INSERT, UPDATE, DELETE",
    },
    # fills the index and removes old conversations without being able to read a word of them
    INGEST_ROLE: {
        "retrieval_knowledgechunk": "SELECT, INSERT, UPDATE, DELETE",
        "retrieval_dishvector": "SELECT, INSERT, UPDATE, DELETE",
        "chat_conversation": "DELETE, SELECT (last_message_at)",
    },
}


def statements() -> list[str]:
    roles = ", ".join(GRANTS)
    return [
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {roles}",
        # revoking on a table leaves the rights given on its columns
        f"REVOKE ALL (last_message_at) ON chat_conversation FROM {roles}",
        *(
            f"GRANT {rights} ON {table} TO {role}"
            for role, tables in GRANTS.items()
            for table, rights in tables.items()
        ),
    ]
