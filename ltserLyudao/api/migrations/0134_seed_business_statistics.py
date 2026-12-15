from django.db import migrations


def seed_2024(apps, schema_editor):
    Category = apps.get_model("api", "BusinessCategory")
    Survey = apps.get_model("api", "BusinessSurvey")
    Count = apps.get_model("api", "BusinessCount")
    alias = schema_editor.connection.alias
    categories = [
        ("休閒娛樂活動", "Recreation"),
        ("伴手禮", "Souvenirs"),
        ("住宿", "Accommodation"),
        ("租車", "Vehicle rental"),
        ("餐飲", "Food and beverage"),
    ]
    survey, _ = Survey.objects.using(alias).get_or_create(
        year=2024, defaults={"is_published": True}
    )
    category_rows = [
        Category.objects.using(alias).get_or_create(
            name=name, defaults={"name_en": name_en, "order": index}
        )[0]
        for index, (name, name_en) in enumerate(categories)
    ]
    rows = [
        ("zhongliao", [12, 3, 32, 1, 25]),
        ("gongguan", [30, 3, 70, 2, 37]),
        ("nanliao", [37, 17, 91, 16, 98]),
    ]
    for village, values in rows:
        for category, value in zip(category_rows, values):
            Count.objects.using(alias).get_or_create(
                survey=survey,
                village=village,
                category=category,
                defaults={"count": value},
            )


class Migration(migrations.Migration):
    dependencies = [("api", "0133_business_statistics")]
    # Preserve later admin edits if this seed migration is reversed and reapplied.
    operations = [migrations.RunPython(seed_2024, migrations.RunPython.noop)]
