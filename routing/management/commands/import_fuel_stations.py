import csv
import logging
from django.core.management.base import BaseCommand
from django.db import transaction
from routing.models import FuelStation

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Import fuel stations from CSV file'
    
    def add_arguments(self, parser):
        parser.add_argument('csv_file', type=str, help='Path to the CSV file')
        parser.add_argument(
            '--batch-size',
            type=int,
            default=1000,
            help='Batch size for bulk insert (default: 1000)'
        )
    
    def handle(self, *args, **options):
        csv_file = options['csv_file']
        batch_size = options['batch_size']
        
        self.stdout.write(f'Importing fuel stations from {csv_file}...')
        
        stations_to_create = []
        count = 0
        skipped = 0
        
        with open(csv_file, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            
            for row in reader:
                try:
                    opis_id = int(row['OPIS Truckstop ID'])
                    
                    # Skip if already exists
                    if FuelStation.objects.filter(opis_id=opis_id).exists():
                        skipped += 1
                        continue
                    
                    retail_price = row['Retail Price']
                    try:
                        retail_price = float(retail_price)
                    except (ValueError, TypeError):
                        retail_price = 0.0
                    
                    rack_id = row['Rack ID']
                    try:
                        rack_id = int(rack_id) if rack_id else None
                    except (ValueError, TypeError):
                        rack_id = None
                    
                    station = FuelStation(
                        opis_id=opis_id,
                        name=row['Truckstop Name'],
                        address=row['Address'],
                        city=row['City'].strip(),
                        state=row['State'].strip(),
                        rack_id=rack_id,
                        retail_price=retail_price,
                    )
                    stations_to_create.append(station)
                    
                    if len(stations_to_create) >= batch_size:
                        with transaction.atomic():
                            FuelStation.objects.bulk_create(stations_to_create, ignore_conflicts=True)
                        count += len(stations_to_create)
                        self.stdout.write(f'  Imported {count} stations...')
                        stations_to_create = []
                        
                except Exception as e:
                    logger.error(f"Error importing row {row}: {e}")
                    skipped += 1
        
        # Insert remaining
        if stations_to_create:
            with transaction.atomic():
                FuelStation.objects.bulk_create(stations_to_create, ignore_conflicts=True)
            count += len(stations_to_create)
        
        self.stdout.write(
            self.style.SUCCESS(
                f'Successfully imported {count} fuel stations. Skipped {skipped} duplicates/errors.'
            )
        )