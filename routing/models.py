from django.db import models
from django.contrib.gis.db import models as gis_models
from django.contrib.gis.geos import Point


class FuelStation(models.Model):
    opis_id = models.IntegerField(unique=True)
    name = models.CharField(max_length=255)
    address = models.TextField()
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=10, decimal_places=6)
    location = gis_models.PointField(srid=4326, null=True, blank=True, geography=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'fuel_stations'
        indexes = [
            models.Index(fields=['state']),
        ]

    def __str__(self):
        return f"{self.name} - {self.city}, {self.state}"

    def save(self, *args, **kwargs):
        if self.latitude is not None and self.longitude is not None:
            self.location = Point(float(self.longitude), float(self.latitude), srid=4326)
        super().save(*args, **kwargs)

    @property
    def lat(self):
        if self.location:
            return self.location.y
        return float(self.latitude) if self.latitude else None

    @property
    def lng(self):
        if self.location:
            return self.location.x
        return float(self.longitude) if self.longitude else None


class RouteRequest(models.Model):
    start_location = models.CharField(max_length=255)
    finish_location = models.CharField(max_length=255)
    start_lat = models.DecimalField(max_digits=9, decimal_places=6)
    start_lng = models.DecimalField(max_digits=9, decimal_places=6)
    finish_lat = models.DecimalField(max_digits=9, decimal_places=6)
    finish_lng = models.DecimalField(max_digits=9, decimal_places=6)
    start_point = gis_models.PointField(srid=4326, geography=True, null=True, blank=True)
    finish_point = gis_models.PointField(srid=4326, geography=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'route_requests'

    def __str__(self):
        return f"{self.start_location} to {self.finish_location}"

    def save(self, *args, **kwargs):
        self.start_point = Point(float(self.start_lng), float(self.start_lat), srid=4326)
        self.finish_point = Point(float(self.finish_lng), float(self.finish_lat), srid=4326)
        super().save(*args, **kwargs)


class FuelStop(models.Model):
    route_request = models.ForeignKey(RouteRequest, on_delete=models.CASCADE, related_name='fuel_stops')
    fuel_station = models.ForeignKey(FuelStation, on_delete=models.CASCADE)
    sequence = models.IntegerField()
    distance_from_start = models.DecimalField(max_digits=10, decimal_places=2)
    gallons_needed = models.DecimalField(max_digits=10, decimal_places=2)
    cost = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        db_table = 'fuel_stops'
        ordering = ['sequence']

    def __str__(self):
        return f"Stop {self.sequence}: {self.fuel_station.name}"