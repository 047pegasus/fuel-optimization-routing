import time
import logging
from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.gis.geos import Point
from routing.models import FuelStation
from routing.services import GeocodingService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Geocode all fuel stations without coordinates'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--batch-size',
            type=int,
            default=50,
            help='Number of stations to process per batch (default: 50)'
        )
        parser.add_argument(
            '--delay',
            type=float,
            default=1.2,
            help='Delay between requests in seconds (default: 1.2 to respect Nominatim rate limit)'
        )
        parser.add_argument(
            '--state',
            type=str,
            default=None,
            help='Only geocode stations in this state (e.g., TX)'
        )
        parser.add_argument(
            '--resume',
            action='store_true',
            help='Resume from last failed station (skip already geocoded)'
        )
    
    def handle(self, *args, **options):
        batch_size = options['batch_size']
        delay = options['delay']
        state_filter = options['state']
        resume = options['resume']
        
        # Get stations without coordinates
        queryset = FuelStation.objects.filter(
            latitude__isnull=True
        ).filter(
            longitude__isnull=True
        )
        
        if state_filter:
            queryset = queryset.filter(state=state_filter.upper())
        
        if resume:
            # Already filtered to only stations without coords
            pass
        
        total = queryset.count()
        self.stdout.write(f'Found {total} stations to geocode')
        
        if total == 0:
            self.stdout.write(self.style.SUCCESS('All stations already geocoded!'))
            return
        
        # Process in batches
        processed = 0
        updated = 0
        failed = 0
        errors = 0
        
        # Use iterator to avoid loading all into memory
        for i, station in enumerate(queryset.iterator(chunk_size=100), 1):
            # Use city, state for geocoding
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
            
            processed += 1
            
            # Be nice to the free API
            if i < total:
                time.sleep(delay)
            
            # Progress update every batch
            if i % batch_size == 0:
                self.stdout.write(
                    f'  Progress: {i}/{total} processed, {updated} updated, {failed} failed'
                )
        
        self.stdout.write(
            self.style.SUCCESS(
                f'Geocoding complete. Processed: {processed}, Updated: {updated}, Failed: {failed}, Errors: {errors}'
            )
        )