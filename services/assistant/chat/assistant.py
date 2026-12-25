"""
turns one question into one checked answer

the model is asked at most twice: to understand the question and to word the answer. what it may see, what it may
recommend and what is shown next to its words is decided here
"""

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from django.conf import settings
from pydantic import BaseModel, ValidationError

from chat import contracts, phrases, prompts
from chat.auth import STAFF_MODE, Principal
from chat.guard import Rejected, check_answer, check_dishes_named, mentions_allergy
from llm.base import (
    BadModelReply,
    JsonRequest,
    LanguageModel,
    ModelRefused,
    ModelUnavailable,
    Task,
    Turn,
    Usage,
)
from ordering.client import OrderingUnavailable, Tools
from ordering.errand import Result, Wanted, run
from retrieval.menu import Dish, MenuUnavailable
from retrieval.search import Found

logger = logging.getLogger("assistant.chat")

DISHES_SHOWN = 3
DISHES_CONSIDERED = 8
# a menu longer than this is not listed by name in the schema of a question
NAMES_IN_SCHEMA = 150
# no call starts later than this after the question came in, so an answer or a refusal comes before the proxy gives up
CALLS_DEADLINE = 50

FindPassages = Callable[..., list[Found]]
OrderDishes = Callable[..., list[int]]
# runs an errand over the tools of the customer who is asking
RunErrand = Callable[[Callable[[Tools], Awaitable[Result]]], Result]


@dataclass
class Reply:
    status: str
    answer: str
    cards: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    notice: str = ""
    # an order counted and waiting for the customer's own confirmation
    draft: dict | None = None
    cart_changed: bool = False
    # for the record of the exchange, never for the page
    chunk_ids: list[int] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


def _card(dish: Dish, reason: str = "") -> dict:
    return {
        "product_id": dish.id,
        "category": dish.category,
        "name": dish.name,
        "price": dish.price,
        "image": dish.image,
        "available": dish.available,
        "allergens": list(dish.allergens),
        "allergens_declared": dish.allergens_declared,
        "reason": reason,
    }


class Assistant:
    def __init__(
        self,
        model: LanguageModel,
        *,
        load_menu: Callable[[], list[Dish]],
        find_passages: FindPassages,
        order_dishes: OrderDishes,
        run_errand: RunErrand | None = None,
    ) -> None:
        self._model = model
        self._load_menu = load_menu
        self._find_passages = find_passages
        self._order_dishes = order_dishes
        self._run_errand = run_errand
        self._usage = Usage()
        self._deadline = 0.0

    def reply(
        self,
        principal: Principal,
        question: str,
        history: list[Turn],
        product_id: int | None = None,
    ) -> Reply:
        self._usage = Usage()
        self._deadline = time.monotonic() + CALLS_DEADLINE
        try:
            reply = self._reply(principal, question, history, product_id)
        except ModelRefused as exc:
            logger.info("the provider withheld an answer", extra={"reason": str(exc)})
            reply = Reply("refused", phrases.FAILED)
        except (BadModelReply, ValidationError) as exc:
            logger.warning("no usable answer from the model", extra={"reason": type(exc).__name__})
            reply = Reply("no_data", phrases.FAILED)
        reply.usage = self._usage
        return reply

    def _reply(
        self, principal: Principal, question: str, history: list[Turn], product_id: int | None
    ) -> Reply:
        staff = principal.mode == STAFF_MODE
        menu = None if staff else self._menu_or_none()
        plan = self._plan(question, history, menu, product_id, staff)
        if plan.intent == "identity":
            return Reply("answered", phrases.IDENTITY_STAFF if staff else phrases.IDENTITY)
        if plan.intent == "small_talk":
            return Reply("answered", phrases.GREETING_STAFF if staff else phrases.GREETING)
        if plan.intent == "out_of_scope":
            return Reply("refused", phrases.OUT_OF_SCOPE_STAFF if staff else phrases.OUT_OF_SCOPE)
        if plan.intent in ("menu", "order") and not staff:
            # an allergy named in any question of the conversation counts, whether the model noticed it or not
            said = [question, *(turn.text for turn in history if turn.author == "user")]
            allergy = (
                plan.mentions_allergy or bool(plan.exclude_allergens) or mentions_allergy(said)
            )
            if plan.intent == "order":
                return self._order(principal, plan, menu, allergy)
            return self._about_menu(plan, menu, allergy)
        return self._how_to(principal, plan.search_query, staff)

    def _order(
        self, principal: Principal, plan: contracts.Plan, menu: list[Dish] | None, allergy: bool
    ) -> Reply:
        if principal.is_guest:
            return Reply("answered", phrases.ORDER_SIGN_IN)
        if self._run_errand is None:
            return Reply("no_data", phrases.ORDER_UNAVAILABLE)
        if menu is None and plan.order_lines:
            return Reply("no_data", phrases.MENU_UNAVAILABLE)
        by_name = {d.name: d for d in menu or []}
        lines = [line for line in plan.order_lines if line.dish in by_name]
        if len(lines) != len(plan.order_lines) or not (lines or plan.order_step):
            return Reply("need_clarification", phrases.ORDER_WHICH_DISH)
        wanted = [Wanted(by_name[i.dish].id, i.dish, i.action, i.quantity) for i in lines]
        try:
            result = self._run_errand(lambda tools: run(tools, wanted, plan.order_step or "cart"))
        except OrderingUnavailable as exc:
            logger.warning("the order tools are unavailable", extra={"reason": str(exc)})
            return Reply("no_data", phrases.ORDER_UNAVAILABLE)
        text = result.text
        if allergy:
            # the dish was asked for by name, so it is not refused, but what is declared about it is said aloud
            changed = [d for d in by_name.values() if d.id in result.changed]
            text = " ".join(
                [
                    text,
                    *(phrases.declared(d.name, d.allergens, d.allergens_declared) for d in changed),
                ]
            )
        return Reply(
            "answered" if result.done else "no_data",
            text,
            notice=phrases.ALLERGY_NOTICE if allergy else "",
            draft=result.draft.model_dump() if result.draft else None,
            cart_changed=result.cart_changed,
        )

    def _menu_or_none(self) -> list[Dish] | None:
        try:
            return self._load_menu()
        except MenuUnavailable as exc:
            logger.warning("the menu is unavailable", extra={"reason": str(exc)})
            return None

    def _ask[T: BaseModel](
        self, task: Task, system: str, turns: list[Turn], schema: dict, contract: type[T]
    ) -> T:
        request = JsonRequest(task, system, turns, schema, settings.LLM_MAX_OUTPUT_TOKENS)
        for attempt in (1, 2):
            if time.monotonic() > self._deadline:
                raise ModelUnavailable("deadline")
            try:
                reply = self._model.generate_json(request)
                self._usage += reply.usage or Usage()
                return contract.model_validate(reply.data)
            except (BadModelReply, ValidationError) as exc:
                if isinstance(exc, BadModelReply):
                    self._usage += exc.usage or Usage()
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _plan(
        self,
        question: str,
        history: list[Turn],
        menu: list[Dish] | None,
        product_id: int | None,
        staff: bool,
    ) -> contracts.Plan:
        dishes = menu or []
        schema = contracts.plan_schema(
            intents=contracts.STAFF_INTENTS if staff else contracts.CUSTOMER_INTENTS,
            ingredients=sorted({name for d in dishes for name in d.ingredients}),
            dishes=[d.name for d in dishes] if len(dishes) <= NAMES_IN_SCHEMA else [],
        )
        data = {"question": question}
        page = next((d.name for d in dishes if d.id == product_id), None)
        if page:
            data["open_page"] = f"карточка «{page}»"
        turns = [*history, Turn("user", json.dumps(data, ensure_ascii=False))]
        plan = self._ask("plan", prompts.plan(staff), turns, schema, contracts.Plan)
        return (
            plan
            if plan.search_query.strip()
            else plan.model_copy(update={"search_query": question})
        )

    def _how_to(self, principal: Principal, query: str, staff: bool) -> Reply:
        unknown = Reply("no_data", phrases.NO_KNOWLEDGE_STAFF if staff else phrases.NO_KNOWLEDGE)
        vector = self._model.embed_query(query).vectors[0]
        passages = self._find_passages(
            query,
            vector,
            audiences=principal.audiences,
            model=self._model.embedding_name,
            min_similarity=settings.MIN_SIMILARITY,
        )
        if not passages:
            return unknown
        data = {
            "question": query,
            "passages": [
                {"number": number, "title": f"{p.title} > {p.section}", "text": p.content}
                for number, p in enumerate(passages, start=1)
            ],
        }
        answer = self._ask(
            "how_to",
            prompts.how_to(),
            [Turn("user", json.dumps(data, ensure_ascii=False))],
            contracts.HOW_TO_SCHEMA,
            contracts.HowToAnswer,
        )
        cited = list(dict.fromkeys(answer.citations))
        if answer.status != "answered" or not answer.answer.strip():
            return unknown
        # an answer that rests on nothing it was given is made up, however sensible it reads
        if not cited or not all(1 <= number <= len(passages) for number in cited):
            logger.warning("an answer without its source was dropped")
            return unknown
        try:
            check_answer(answer.answer)
        except Rejected as exc:
            logger.warning("an answer was dropped", extra={"rule": str(exc)})
            return unknown
        used = [passages[number - 1] for number in cited]
        return Reply(
            "answered",
            answer.answer.strip(),
            sources=[{"title": p.title, "section": p.section} for p in used],
            chunk_ids=[p.id for p in used],
        )

    def _about_menu(self, plan: contracts.Plan, menu: list[Dish] | None, allergy: bool) -> Reply:
        if menu is None:
            return Reply("no_data", phrases.MENU_UNAVAILABLE)
        asked = [d for d in menu if d.name in plan.dishes]
        if allergy:
            return self._about_allergens(plan, menu, asked)
        fitting = [d for d in asked if _fits(d, plan)]
        fitting = fitting or [d for d in menu if d.available and _fits(d, plan)]
        if not fitting:
            return Reply("no_data", phrases.NOTHING_FITS)
        considered = self._nearest(plan.search_query, fitting)[:DISHES_CONSIDERED]
        data = {
            "question": plan.search_query,
            "dishes": [
                {
                    "id": d.id,
                    "name": d.name,
                    "category": d.category,
                    "description": d.description,
                    "ingredients": list(d.ingredients),
                    "price": d.price,
                    "available": d.available,
                }
                for d in considered
            ],
        }
        answer = self._ask(
            "menu",
            prompts.menu(),
            [Turn("user", json.dumps(data, ensure_ascii=False))],
            contracts.MENU_SCHEMA,
            contracts.MenuAnswer,
        )
        notice = phrases.PARTLY_LISTED if plan.unlisted_exclusions else ""
        return _shown(answer, considered, menu, notice)

    def _about_allergens(self, plan: contracts.Plan, menu: list[Dish], asked: list[Dish]) -> Reply:
        """answered from the storefront's data alone: the wording of a model is not worth a mistake here"""
        excluded = [a for a in plan.exclude_allergens if a in contracts.ALLERGENS]
        if asked:
            return Reply(
                "answered",
                " ".join(
                    phrases.declared(d.name, d.allergens, d.allergens_declared)
                    for d in asked[:DISHES_SHOWN]
                ),
                cards=[_card(d) for d in asked[:DISHES_SHOWN]],
                notice=phrases.ALLERGY_NOTICE,
            )
        misread = len(excluded) != len(plan.exclude_allergens)
        if plan.unlisted_exclusions or misread or not (excluded or plan.exclude_ingredients):
            return Reply(
                "need_clarification", phrases.UNKNOWN_EXCLUSION, notice=phrases.ALLERGY_NOTICE
            )
        fitting = [
            d
            for d in menu
            if d.available
            and d.allergens_declared
            and not set(excluded) & set(d.allergens)
            and _fits(d, plan)
        ]
        if not fitting:
            return Reply("no_data", phrases.NOTHING_FITS, notice=phrases.ALLERGY_NOTICE)
        chosen = self._nearest(plan.search_query, fitting)[:DISHES_SHOWN]
        named = [*excluded, *[i for i in plan.exclude_ingredients if i not in excluded]]
        return Reply(
            "answered",
            phrases.without(named),
            cards=[_card(d) for d in chosen],
            notice=phrases.ALLERGY_NOTICE,
        )

    def _nearest(self, query: str, dishes: list[Dish]) -> list[Dish]:
        if len(dishes) == 1:
            return dishes
        by_id = {d.id: d for d in dishes}
        vector = self._model.embed_query(query).vectors[0]
        return [
            by_id[pid]
            for pid in self._order_dishes(list(by_id), vector, model=self._model.embedding_name)
        ]


def _fits(dish: Dish, plan: contracts.Plan) -> bool:
    has = set(dish.ingredients)
    return (
        (plan.category is None or dish.category == plan.category)
        and (plan.max_price is None or dish.price <= plan.max_price)
        and has.issuperset(plan.include_ingredients)
        and has.isdisjoint(plan.exclude_ingredients)
    )


def _shown(
    answer: contracts.MenuAnswer, considered: list[Dish], menu: list[Dish], notice: str
) -> Reply:
    by_id = {d.id: d for d in considered}
    picked: dict[int, str] = {}
    for item in answer.recommendations:
        # an id the model was not given is not a dish it can recommend
        if item.product_id in by_id and len(picked) < DISHES_SHOWN:
            picked.setdefault(item.product_id, item.reason.strip())
    chosen = [by_id[pid] for pid in picked]
    text = answer.answer.strip()
    names, allowed = [d.name for d in menu], [d.name for d in chosen]
    try:
        for part in (text, *picked.values()):
            check_answer(part)
            check_dishes_named(part, menu=names, allowed=allowed)
    except Rejected as exc:
        logger.warning("the wording of an answer was dropped", extra={"rule": str(exc)})
        text, picked = "", dict.fromkeys(picked, "")
    if not chosen:
        if answer.status == "need_clarification" and text:
            return Reply("need_clarification", text)
        return Reply("no_data", phrases.NOTHING_FITS)
    return Reply(
        "need_clarification" if answer.status == "need_clarification" and text else "answered",
        text or phrases.PICKED,
        cards=[_card(d, picked[d.id]) for d in chosen],
        notice=notice,
    )
