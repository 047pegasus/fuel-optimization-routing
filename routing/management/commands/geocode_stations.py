import time
import logging
from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.gis.geos import Point
from routing.models import FuelStation
from routing.services import GeocodingService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Geocode fuel stations to get latitude/longitude'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help='Limit number of stations to geocode'
        )
        parser.add_argument(
            '--delay',
            type=float,
            default=1.0,
            help='Delay between requests in seconds (default: 1.0)'
        )
    
    def handle(self, *args, **options):
        limit = options['limit']
        delay = options['delay']
        
        # Get stations without coordinates
        queryset = FuelStation.objects.filter(
            latitude__isnull=True
        ).filter(
            longitude__isnull=True
        )
        
        if limit:
            queryset = queryset[:limit]
        
        total = queryset.count()
        self.stdout.write(f'Geocoding {total} fuel stations...')
        
        updated = 0
        failed = 0
        
        for i, station in enumerate(queryset, 1):
            # Use city, state for geocoding - more reliable than full address with highway exits
            full_address = f"{station.city}, {station.state}, USA"
            
            self.stdout.write(f'  [{i}/{total}] Geocoding: {station.name}, {station.city}, {station.state}...')
            
            coords = GeocodingService.geocode(full_address)
            
            if coords:
                lat, lng = coords
                station.latitude = lat
                station.longitude = lng
                station.location = Point(float(lng), float(lat), srid=4326)
                station.save(update_fields=['latitude', 'longitude', 'location', 'updated_at'])
                updated += 1
                self.stdout.write(f'    -> Found: {lat}, {lng}')
            else:
                failed += 1
                self.stdout.write(f'    -> Failed to geocode')
            
            # Be nice to the free API
            time.sleep(delay)
        
        self.stdout.write(
            self.style.SUCCESS(
                f'Geocoding complete. Updated: {updated}, Failed: {failed}'
            )
        )