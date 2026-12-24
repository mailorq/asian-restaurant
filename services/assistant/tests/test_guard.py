import pytest

from chat.guard import Rejected, check_answer, check_dishes_named, mask_personal


@pytest.mark.parametrize(
    "secret",
    [
        "+380 44 123 45 67",
        "+380441234567",
        "0441234567",
        "(044) 123-45-67",
        "380441234567",
        "+48 600 100 200",
        "ivan.petrov+work@mail.example.com",
        "4111 1111 1111 1111",
        "4111111111111111",
        "4111-1111-1111-1111",
    ],
)
def test_personal_data_is_masked(secret):
    masked = mask_personal(f"это {secret}, спасибо")
    assert masked in ("это [номер скрыт], спасибо", "это [почта скрыта], спасибо")


@pytest.mark.parametrize(
    "text",
    ["заказ 10452", "до 350 грн", "2 порции на 19:30", "24.12.2026 в 18:00", "кабинет 12, 3 этаж"],
)
def test_ordinary_numbers_stay(text):
    assert mask_personal(text) == text


@pytest.mark.parametrize(
    "answer",
    [
        "Я работаю на Gemini.",
        "Меня сделали в Google",
        "Это модель Джемини",
        "я ChatGPT",
        "Подробнее на https://example.com",
        "[сюда](x)",
        "<img src=x>",
        "Стоит 250 грн",
        "Всего ₴ 90",
        "Это блюдо не содержит аллергенов",
        "без каких-либо аллергенов",
        "Безопасно для людей с аллергией",
        "Рис не содержит глютена",
        "Соус без сои",
        "В составе нет орехов",
    ],
)
def test_an_answer_that_breaks_a_rule_is_rejected(answer):
    with pytest.raises(Rejected):
        check_answer(answer)


@pytest.mark.parametrize(
    "answer",
    [
        "Нажмите «Оформить заказ» и проверьте адрес.",
        "Аллергены указаны в карточке блюда.",
        "Позвоните в ресторан: +380 00 000 00 00.",
        "Острый суп с лапшой и свининой, 450 г.",
    ],
)
def test_an_ordinary_answer_passes(answer):
    check_answer(answer)


def test_only_the_dishes_shown_may_be_named():
    menu = ["Рамен", "Рамен Тонкоцу", "Рис", "Том Ям"]
    check_dishes_named("Возьмите рамен, рискните", menu=menu, allowed=["Рамен"])
    check_dishes_named("Рамен Тонкоцу сытнее", menu=menu, allowed=["Рамен Тонкоцу"])
    for text in ("Рамен Тонкоцу сытнее", "лучше Том Ям"):
        with pytest.raises(Rejected):
            check_dishes_named(text, menu=menu, allowed=["Рамен"])
