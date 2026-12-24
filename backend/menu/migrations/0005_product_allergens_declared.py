from django.db import migrations, models


def declared_where_listed(apps, schema_editor):
    # an empty field said nothing about whether anyone checked it, so only a filled one counts as declared
    apps.get_model("menu", "Product").objects.exclude(allergens="").update(allergens_declared=True)


class Migration(migrations.Migration):
    dependencies = [("menu", "0004_change_authors")]

    # a database default for a row of the release before: it may create a product while this one migrates
    operations = [
        migrations.AddField(
            model_name="product",
            name="allergens_declared",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Отметьте, когда поле «Аллергены» проверено, в том числе если аллергенов нет",
                verbose_name="аллергены проверены",
            ),
        ),
        migrations.RunPython(declared_where_listed, migrations.RunPython.noop),
    ]
