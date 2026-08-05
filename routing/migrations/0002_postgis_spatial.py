import django.contrib.gis.db.models.fields
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('routing', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            "CREATE EXTENSION IF NOT EXISTS postgis",
            "DROP EXTENSION IF EXISTS postgis",
        ),
        migrations.AddField(
            model_name='fuelstation',
            name='location',
            field=django.contrib.gis.db.models.fields.PointField(geography=True, srid=4326, null=True, blank=True, spatial_index=True),
        ),
        migrations.AddField(
            model_name='routerequest',
            name='finish_point',
            field=django.contrib.gis.db.models.fields.PointField(geography=True, srid=4326, null=True, blank=True, spatial_index=True),
        ),
        migrations.AddField(
            model_name='routerequest',
            name='start_point',
            field=django.contrib.gis.db.models.fields.PointField(geography=True, srid=4326, null=True, blank=True, spatial_index=True),
        ),
        migrations.RemoveIndex(
            model_name='fuelstation',
            name='fuel_statio_latitud_c84538_idx',
        ),
    ]
