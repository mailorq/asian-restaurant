"""
the json the model has to answer with, and the same rules checked again here

the provider does not hold a model to string lengths or to what a list may refer to, so its schema steers the answer
and these classes decide
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ALLERGENS = ("глютен", "яйцо", "молоко", "соя", "кунжут", "рыба", "ракообразные", "арахис")
CATEGORIES = ("dish", "drink", "dessert")
CUSTOMER_INTENTS = ("menu", "how_to", "order", "identity", "small_talk", "out_of_scope")
STAFF_INTENTS = ("how_to", "identity", "small_talk", "out_of_scope")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderLine(_Strict):
    dish: str
    action: Literal["add", "less", "set", "remove"]
    # no upper bound: a number over the cart limit is refused aloud where the cart is changed
    quantity: int = Field(ge=0)


class Plan(_Strict):
    intent: Literal["menu", "how_to", "order", "identity", "small_talk", "out_of_scope"]
    search_query: str = Field(max_length=1000)
    mentions_allergy: bool = False
    category: Literal["dish", "drink", "dessert"] | None = None
    max_price: int | None = Field(default=None, ge=0)
    exclude_allergens: list[str] = []
    include_ingredients: list[str] = []
    exclude_ingredients: list[str] = []
    unlisted_exclusions: bool = False
    dishes: list[str] = []
    order_lines: list[OrderLine] = Field(default=[], max_length=5)
    order_step: Literal["cart", "checkout", "status"] | None = None


class HowToAnswer(_Strict):
    status: Literal["answered", "no_data"]
    answer: str = Field(max_length=900)
    citations: list[int] = Field(max_length=5)


class Recommendation(_Strict):
    product_id: int
    reason: str = Field(max_length=200)


class MenuAnswer(_Strict):
    status: Literal["answered", "need_clarification", "no_data"]
    answer: str = Field(max_length=900)
    recommendations: list[Recommendation] = Field(max_length=10)


def _object(required: tuple[str, ...], properties: dict) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(required),
        "properties": properties,
    }


# the plan schema states no lengths or bounds: with closed lists as long as a menu gemini refuses such a schema
# as too complex. they are said in words, and the classes above decide
def _listed(values: tuple[str, ...] | list[str], at_most: int, description: str) -> dict:
    return {
        "type": "array",
        "description": f"{description}, не больше {at_most}",
        "items": {"type": "string", "enum": list(values)},
    }


def plan_schema(
    *, intents: tuple[str, ...], ingredients: list[str] = (), dishes: list[str] = ()
) -> dict:
    """ingredients and dishes are offered as closed lists, so the model can only name what the menu has"""
    properties: dict = {
        "intent": {"type": "string", "enum": list(intents)},
        "search_query": {
            "type": "string",
            "description": "вопрос целиком, понятный без истории разговора",
        },
    }
    if "menu" in intents:
        properties |= {
            "mentions_allergy": {
                "type": "boolean",
                "description": "речь об аллергии или непереносимости",
            },
            "category": {"type": ["string", "null"], "enum": [*CATEGORIES, None]},
            "max_price": {"type": ["integer", "null"], "description": "предел цены одной позиции"},
            "exclude_allergens": _listed(ALLERGENS, 8, "аллергены, которых быть не должно"),
            "unlisted_exclusions": {
                "type": "boolean",
                "description": "человек исключает то, чего нет ни в списке аллергенов, ни в списке ингредиентов",
            },
        }
        if ingredients:
            properties |= {
                "include_ingredients": _listed(
                    ingredients, 5, "что обязательно должно быть в составе"
                ),
                "exclude_ingredients": _listed(
                    ingredients, 20, "чего в составе быть не должно, со всеми разновидностями"
                ),
            }
        if dishes:
            properties["dishes"] = _listed(
                dishes, 3, "позиции меню, о которых человек спрашивает по названию"
            )
            properties["order_lines"] = {
                "type": "array",
                "description": "что сделать с позициями корзины, только при intent=order, не больше 5",
                "items": _object(
                    ("dish", "action", "quantity"),
                    {
                        "dish": {"type": "string", "enum": list(dishes)},
                        "action": {
                            "type": "string",
                            "enum": ["add", "less", "set", "remove"],
                            "description": "add прибавляет, less убавляет на названное число, "
                            "set задает точное число, remove убирает позицию целиком",
                        },
                        "quantity": {
                            "type": "integer",
                            "description": "число, которое назвал человек, как есть, даже очень большое",
                        },
                    },
                ),
            }
        properties["order_step"] = {
            "type": ["string", "null"],
            "enum": ["cart", "checkout", "status", None],
            "description": "при intent=order: чем закончить",
        }
        required = (
            "intent",
            "search_query",
            "mentions_allergy",
            "exclude_allergens",
            "unlisted_exclusions",
        )
    else:
        required = ("intent", "search_query")
    return _object(required, properties)


HOW_TO_SCHEMA = _object(
    ("status", "answer", "citations"),
    {
        "status": {"type": "string", "enum": ["answered", "no_data"]},
        "answer": {"type": "string"},
        "citations": {
            "type": "array",
            "maxItems": 5,
            "items": {"type": "integer"},
            "description": "номера фрагментов, из которых взят ответ",
        },
    },
)

MENU_SCHEMA = _object(
    ("status", "answer", "recommendations"),
    {
        "status": {"type": "string", "enum": ["answered", "need_clarification", "no_data"]},
        "answer": {"type": "string"},
        "recommendations": {
            "type": "array",
            "maxItems": 3,
            "items": _object(
                ("product_id", "reason"),
                {
                    "product_id": {"type": "integer"},
                    "reason": {"type": "string"},
                },
            ),
        },
    },
)
