from django.core.management.base import BaseCommand
from django.db import connection, transaction

from retrieval.access import statements


class Command(BaseCommand):
    help = "Hands each database role the tables it may touch; run by their owner after a migration."

    def handle(self, *args, **options) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            for statement in statements():
                cursor.execute(statement)
        self.stdout.write("tables granted")
