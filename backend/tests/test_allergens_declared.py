"""an empty list of allergens and a list nobody filled in are told apart"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from menu.models import Product
from tests.admin_forms import rendered_form

BEFORE = ("menu", "0004_change_authors")


@pytest.mark.django_db(transaction=True)
def test_only_dishes_with_listed_allergens_were_declared_before_the_flag():
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([BEFORE])
        old = MigrationExecutor(connection).loader.project_state([BEFORE]).apps
        for code, allergens in (("listed", "соя"), ("empty", "")):
            old.get_model("menu", "Product").objects.create(
                code=code, category="dish", name=code, description="", price=1, allergens=allergens
            )
    finally:
        MigrationExecutor(connection).migrate(leaves)
    assert dict(Product.objects.values_list("code", "allergens_declared")) == {
        "listed": True,
        "empty": False,
    }


@pytest.mark.django_db
def test_the_flag_reaches_the_menu_and_is_set_in_the_admin(admin_client, api, make_product):
    product = make_product()
    assert api.get(f"/api/menu/products/{product.pk}").json()["allergens_declared"] is False
    url = f"/admin/menu/product/{product.pk}/change/"
    form = rendered_form(admin_client, url)
    assert admin_client.post(url, {**form, "allergens_declared": "on"}).status_code == 302
    assert api.get(f"/api/menu/products/{product.pk}").json()["allergens_declared"] is True
