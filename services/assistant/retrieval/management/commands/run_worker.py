import logging
import signal
import threading

from django.core.management.base import BaseCommand

from chat.retention import delete_old_conversations
from config.db import release_connection
from llm.base import ModelError
from llm.counters import CountersUnavailable, LimitReached
from llm.provider import language_model
from retrieval.indexing import index_knowledge, index_menu
from retrieval.menu import MenuUnavailable, load_menu

logger = logging.getLogger("assistant.worker")

# what can fail while another service is away; the next round tries again and the index keeps what it had
AWAY = (ModelError, LimitReached, CountersUnavailable, MenuUnavailable)


class Command(BaseCommand):
    help = (
        "Keeps the index equal to the knowledge base and the menu, and removes old conversations."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--once", action="store_true", help="one round, failing when a step fails"
        )
        parser.add_argument("--interval", type=int, default=300, help="seconds between rounds")

    def handle(self, *args, **options) -> None:
        if options["once"]:
            for _, step in self._steps():
                step()
            return
        stop = threading.Event()
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, lambda *_: stop.set())
        while not stop.is_set():
            for title, step in self._steps():
                try:
                    step()
                except AWAY as exc:
                    logger.warning(
                        "step postponed", extra={"step": title, "reason": type(exc).__name__}
                    )
                except Exception:
                    logger.exception("step failed", extra={"step": title})
            release_connection()
            stop.wait(options["interval"])

    @staticmethod
    def _steps():
        return (
            ("knowledge", lambda: index_knowledge(language_model())),
            ("menu", lambda: index_menu(language_model(), load_menu())),
            ("retention", delete_old_conversations),
        )
