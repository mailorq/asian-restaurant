"""
a model of fixed rules: the service runs end to end without a key or a network, in tests and in local work

its vectors hash letter trigrams, so texts sharing words are close and search behaves like search
"""

import json
import math
import re
import zlib

from llm.base import (
    EMBEDDING_DIMENSIONS,
    EmbeddingReply,
    JsonReply,
    JsonRequest,
    Passage,
    Usage,
)

_INTENTS = (
    ("identity", ("кто ты", "какая модель", "какая ты модель", "ты робот", "ты бот")),
    (
        "menu",
        (
            "посовету",
            "что взять",
            "что поесть",
            "выбрать",
            "подбери",
            "блюд",
            "напит",
            "десерт",
            "остр",
            "без ",
            "аллерг",
            "состав",
        ),
    ),
    (
        "how_to",
        (
            "как ",
            "где ",
            "почему",
            "можно ли",
            "когда",
            "сколько",
            "статус",
            "парол",
            "остат",
            "заказ",
            "роль",
        ),
    ),
    ("small_talk", ("привет", "здравств", "спасибо", "добрый")),
)
_ORDER = re.compile(
    r"\b(?:добав|полож|убер|удали|оформи|закажи|что в (?:моей )?корзин|где мой заказ)"
)
_HOW = re.compile(r"^(?:а )?(?:как|где|можно ли|почему)\b(?! мой заказ)")
_CATEGORIES = (("drink", "напит"), ("dessert", "десерт"), ("dish", "блюд"))


def _vector(text: str) -> list[float]:
    values = [0.0] * EMBEDDING_DIMENSIONS
    for word in re.findall(r"\w+", text.casefold()):
        padded = f" {word} "
        for start in range(len(padded) - 2):
            values[zlib.crc32(padded[start : start + 3].encode()) % EMBEDDING_DIMENSIONS] += 1.0
    length = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / length for v in values]


def _mentions(text: str, name: str) -> bool:
    # word stems, since a question declines the names it uses
    stems = [w[: max(4, len(w) - 2)] for w in re.findall(r"\w+", name.casefold())]
    return bool(stems) and all(stem in text for stem in stems)


class FakeModel:
    name = "fake"
    embedding_name = "fake-embedding"

    def generate_json(self, request: JsonRequest) -> JsonReply:
        data = json.loads(request.turns[-1].text)
        reply = {"plan": self._plan, "how_to": self._how_to, "menu": self._menu}[request.task](
            data, request.schema
        )
        return JsonReply(reply, Usage(len(request.turns[-1].text) // 3, 50))

    @staticmethod
    def _plan(data: dict, schema: dict) -> dict:
        text = data["question"].casefold()
        fields = schema["properties"]
        intent = next(
            (name for name, marks in _INTENTS if any(m in text for m in marks)), "out_of_scope"
        )
        if _ORDER.search(text) and not _HOW.search(text):
            intent = "order"
        if intent not in fields["intent"]["enum"]:
            intent = "how_to"
        reply = {
            "intent": intent,
            "search_query": data["question"],
            "mentions_allergy": "аллерг" in text,
        }
        if intent == "order":
            offered = fields.get("order_lines") or {}
            names = offered.get("items", {}).get("properties", {}).get("dish", {}).get("enum", [])
            number = re.search(r"\d+", text)
            action = "add"
            if re.search(r"убер|удали", text):
                action = "less" if number else "remove"
            reply["order_lines"] = [
                {
                    "dish": name,
                    "action": action,
                    "quantity": int(number.group()) if number else 1,
                }
                for name in names
                if _mentions(text, name)
            ][:5]
            wants_order = re.search(r"оформи|закажи", text)
            wants_status = "где мой заказ" in text
            wants_cart = reply["order_lines"] or "корзин" in text
            reply["order_step"] = (
                "checkout"
                if wants_order
                else "status"
                if wants_status
                else "cart"
                if wants_cart
                else None
            )
            return reply
        if intent != "menu":
            return reply
        excluded = " ".join(re.findall(r"(?:без|аллерги\w* на)\s+(\w+)", text))
        price = re.search(r"до (\d+)", text)
        reply["category"] = next((name for name, mark in _CATEGORIES if mark in text), None)
        reply["max_price"] = int(price.group(1)) if price else None

        def listed(field: str, where: str) -> list[str]:
            known = (fields.get(field) or {}).get("items", {}).get("enum", [])
            return [name for name in known if _mentions(where, name)]

        reply["exclude_allergens"] = listed("exclude_allergens", excluded)
        reply["exclude_ingredients"] = listed("exclude_ingredients", excluded)
        reply["dishes"] = listed("dishes", text)
        reply["unlisted_exclusions"] = bool(excluded) and not (
            reply["exclude_allergens"] or reply["exclude_ingredients"]
        )
        return reply

    @staticmethod
    def _how_to(data: dict, schema: dict) -> dict:
        first = data["passages"][0]
        sentence = re.split(r"(?<=[.!?])\s", first["text"].strip())[0]
        return {"status": "answered", "answer": sentence[:400], "citations": [first["number"]]}

    @staticmethod
    def _menu(data: dict, schema: dict) -> dict:
        picked = data["dishes"][:3]
        return {
            "status": "answered",
            "answer": "Вот что подойдет под ваш запрос.",
            "recommendations": [
                {"product_id": d["id"], "reason": d["description"][:100]} for d in picked
            ],
        }

    def embed_query(self, text: str) -> EmbeddingReply:
        return EmbeddingReply([_vector(text)])

    def embed_passages(self, passages: list[Passage]) -> EmbeddingReply:
        return EmbeddingReply([_vector(f"{p.title} {p.text}") for p in passages])
