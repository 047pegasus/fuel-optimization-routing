import time
from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone
from django.contrib.gis.geos import Point
from routing.models import FuelStation
from routing.services import GeocodingService

US_STATES = {
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
    'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
    'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY',
    'DC',
}


class Command(BaseCommand):
    help = ('Re-geocode fuel stations so they sit on their real city coordinates rather than '
            'state-centroid fallback coordinates. Deduplicates by unique city/state so the '
            'number of Nominatim API calls is minimized (one call per city).')

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help='Maximum number of unique cities to re-geocode (for testing)'
        )
        parser.add_argument(
            '--delay',
            type=float,
            default=1.1,
            help='Delay between requests in seconds (default: 1.1)'
        )
        parser.add_argument(
            '--state',
            type=str,
            default=None,
            help='Only re-geocode cities in this state (e.g., TX)'
        )
        parser.add_argument(
            '--resume',
            action='store_true',
            help='Skip cities whose stations already sit on their real (non-centroid) coordinates'
        )

    def handle(self, *args, **options):
        limit = options['limit']
        delay = options['delay']
        state_filter = options['state']
        resume = options['resume']

        stations = FuelStation.objects.exclude(latitude__isnull=True).exclude(longitude__isnull=True)
        if state_filter:
            stations = stations.filter(state=state_filter.upper())
        else:
            # Skip Canadian stations - the dataset is US-focused
            non_us = [s for s in stations.values_list('state', flat=True).distinct() if s not in US_STATES]
            stations = stations.exclude(state__in=non_us)

        # Group by unique (city, state) - one Nominatim call per unique city
        city_state_ids = {}
        for s in stations.only('id', 'city', 'state'):
            key = (s.city.strip().title(), s.state.upper())
            city_state_ids.setdefault(key, []).append(s.id)

        keys = sorted(city_state_ids.keys())

        if resume:
            # A station is still on a centroid if its (lat, lng) is shared by >= 5 stations
            clusters = set(
                FuelStation.objects.exclude(latitude__isnull=True).exclude(longitude__isnull=True)
                .values_list('latitude', 'longitude')
                .annotate(c=Count('id'))
                .filter(c__gte=5)
                .values_list('latitude', 'longitude')
            )
            remaining = []
            for key in keys:
                ids = city_state_ids[key]
                positions = FuelStation.objects.filter(id__in=ids).values_list('latitude', 'longitude')
                if any((lat, lng) in clusters for lat, lng in positions):
                    remaining.append(key)
            skipped = len(keys) - len(remaining)
            keys = remaining
            if skipped:
                self.stdout.write(f'Skipping {skipped} already-fixed cities (--resume)')

        if limit:
            keys = keys[:limit]

        total_cities = len(keys)
        total_stations = sum(len(city_state_ids[k]) for k in keys)
        self.stdout.write(f'Re-geocoding {total_stations} stations across {total_cities} unique cities...')

        updated = 0
        failed = 0

        for i, key in enumerate(keys, 1):
            city, state = key
            ids = city_state_ids[key]
            address = f"{city}, {state}, USA"

            self.stdout.write(
                f'  [{i}/{total_cities}] Geocoding: {city}, {state} ({len(ids)} stations)...'
            )

            coords = GeocodingService.geocode(address)

            if coords:
                lat, lng = coords
                FuelStation.objects.filter(id__in=ids).update(
                    latitude=lat, longitude=lng,
                    location=Point(float(lng), float(lat), srid=4326),
                    updated_at=timezone.now()
                )
                updated += len(ids)
                self.stdout.write(f'    -> {lat:.5f}, {lng:.5f}')
            else:
                failed += len(ids)
                self.stdout.write('    -> Failed to geocode')

            if i < total_cities:
                time.sleep(delay)

            if i % 100 == 0 or i == total_cities:
                self.stdout.write(
                    f'  Progress: {i}/{total_cities} cities, {updated}/{total_stations} stations updated, '
                    f'{failed} failed'
                )

        self.stdout.write(self.style.SUCCESS(
            f'Re-geocoding complete. Updated: {updated}, Failed: {failed}'
        ))
