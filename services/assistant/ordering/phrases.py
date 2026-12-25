"""what the customer is told about the cart and the order, with the numbers of the storefront"""

from ordering.client import Cart, OrderState

PREPARED = (
    "Посчитал заказ, проверьте его ниже. Он оформится, только когда вы нажмете «Подтвердить заказ»."
)
HALFWAY = "Не получилось довести дело до конца. Проверьте корзину, часть могла измениться."


def money(value: float) -> str:
    return f"{value:.2f}".removesuffix(".00") + " ₴"


def _quoted(name: str) -> str:
    # a name that carries its own quotes is not wrapped in a second pair
    return name if "«" in name else f"«{name}»"


def _dish(name: str, quantity: int) -> str:
    return f"{_quoted(name)} × {quantity}"


def cart_holds(cart: Cart) -> str:
    if not cart.items:
        return "Корзина пуста."
    lines = ", ".join(_dish(i.name, i.quantity) for i in cart.items)
    return f"Сейчас в корзине: {lines}. Всего {money(cart.total)}."


def changed(name: str, had: int, now: int, *, wanted: int) -> str:
    if now != wanted:
        return f"{_quoted(name)}: в наличии меньше, чем вы просите, в корзине теперь {now}."
    if now == 0:
        return f"Убрал из корзины {_quoted(name)}."
    if had == 0:
        return f"Добавил в корзину {_dish(name, now)}."
    return f"{_quoted(name)}: было {had}, стало {now}."


def too_many(name: str, limit: int) -> str:
    return f"{_quoted(name)} не изменил: помощник кладет не больше {limit} порций одной позиции."


def already(name: str, quantity: int) -> str:
    if quantity == 0:
        return f"{_quoted(name)} в корзине и так нет."
    return f"{_quoted(name)}: в корзине уже {quantity}."


def not_changed(name: str, reason: Exception) -> str:
    return f"{_quoted(name)} не изменил. {refused(reason)}"


def moving(name: str) -> str:
    return f"{_quoted(name)} не изменил: корзина меняется прямо сейчас. Повторите через несколько секунд."


def refused(reason: Exception) -> str:
    return str(reason).strip().rstrip(".") + "."


def order_state(order: OrderState) -> str:
    return (
        f"Последний заказ №{order.order_id}: «{order.status_name}», сумма {money(order.total)}. "
        "Подробности на странице «Мои заказы»."
    )
