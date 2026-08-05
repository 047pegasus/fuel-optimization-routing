from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = 'Backfill the PostGIS location column from latitude/longitude for all fuel stations'

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE fuel_stations
                SET location = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
                WHERE location IS NULL
                  AND latitude IS NOT NULL
                  AND longitude IS NOT NULL
            """)
            updated = cursor.rowcount
        self.stdout.write(self.style.SUCCESS(f'Backfilled location for {updated} fuel stations.'))
