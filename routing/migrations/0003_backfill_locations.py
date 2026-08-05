from django.db import migrations


def backfill_location(apps, schema_editor):
    """Populate the PostGIS location column from latitude/longitude."""
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        cursor.execute("""
            UPDATE fuel_stations
            SET location = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            WHERE location IS NULL
              AND latitude IS NOT NULL
              AND longitude IS NOT NULL
        """)


class Migration(migrations.Migration):

    dependencies = [
        ('routing', '0002_postgis_spatial'),
    ]

    operations = [
        migrations.RunPython(backfill_location, migrations.RunPython.noop),
    ]
