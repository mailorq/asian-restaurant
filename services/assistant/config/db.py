from django.db import connection


def release_connection() -> None:
    """gives the pooled connection back before a slow call to another service; the next query takes one again"""
    if not connection.in_atomic_block:
        connection.close()
