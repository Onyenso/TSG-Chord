# Adds the device category (phone or laptop) to StockItem and Watch.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("watches", "0001_initial"),
    ]

    operations = [
        # StockItem.category is required, so rows that already exist need a
        # value when the column is added. Before phones were added all the
        # stock was laptops, so "laptop" is used for them once, here, and
        # preserve_default=False keeps it out of the model: new items must
        # still pick a category. Reloading demo_stock afterwards sets the
        # right category on every demo item anyway.
        migrations.AddField(
            model_name="stockitem",
            name="category",
            field=models.CharField(
                choices=[("phone", "Phone"), ("laptop", "Laptop")],
                default="laptop",
                max_length=10,
            ),
            preserve_default=False,
        ),
        # Blank on a watch means "any device", so existing watches get ""
        # and keep matching exactly what they matched before.
        migrations.AddField(
            model_name="watch",
            name="category",
            field=models.CharField(
                blank=True,
                choices=[("phone", "Phone"), ("laptop", "Laptop")],
                max_length=10,
            ),
        ),
    ]
