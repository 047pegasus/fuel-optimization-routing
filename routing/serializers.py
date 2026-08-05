from rest_framework import serializers
from .models import FuelStation, RouteRequest, FuelStop


class FuelStationSerializer(serializers.ModelSerializer):
    class Meta:
        model = FuelStation
        fields = ['opis_id', 'name', 'address', 'city', 'state', 'rack_id', 'retail_price', 'latitude', 'longitude']


class FuelStopSerializer(serializers.ModelSerializer):
    station = FuelStationSerializer(source='fuel_station', read_only=True)
    
    class Meta:
        model = FuelStop
        fields = ['sequence', 'station', 'distance_from_start', 'gallons_needed', 'cost']


class RouteRequestSerializer(serializers.ModelSerializer):
    fuel_stops = FuelStopSerializer(many=True, read_only=True)
    total_distance = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    total_cost = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    total_gallons = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    route_geometry = serializers.JSONField(read_only=True)
    
    class Meta:
        model = RouteRequest
        fields = ['id', 'start_location', 'finish_location', 'start_lat', 'start_lng', 
                  'finish_lat', 'finish_lng', 'fuel_stops', 'total_distance', 
                  'total_cost', 'total_gallons', 'route_geometry', 'created_at']
        read_only_fields = ['id', 'created_at']


class RouteCalculateSerializer(serializers.Serializer):
    start_location = serializers.CharField(max_length=255)
    finish_location = serializers.CharField(max_length=255)
    start_lat = serializers.FloatField(required=False, allow_null=True)
    start_lng = serializers.FloatField(required=False, allow_null=True)
    finish_lat = serializers.FloatField(required=False, allow_null=True)
    finish_lng = serializers.FloatField(required=False, allow_null=True)
    forced_station_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=[],
    )
    initial_fuel = serializers.ChoiceField(
        choices=[('full', 'Full'), ('half', 'Half'), ('empty', 'Empty')],
        required=False,
        default='full',
    )