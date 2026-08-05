from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from django.db.models import QuerySet
from django.core.cache import cache
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import requests

import orjson

from .models import FuelStation, RouteRequest, FuelStop
from .serializers import RouteRequestSerializer, RouteCalculateSerializer, FuelStationSerializer
from .services import GeocodingService, RoutingService, FuelOptimizationService, RoutingServiceError


class LocationSuggestView(APIView):
    """Return location suggestions from Nominatim for the search boxes"""

    def get(self, request):
        query = request.query_params.get('q', '').strip()
        if len(query) < 3:
            return Response([])

        params = {
            'q': query,
            'format': 'json',
            'limit': 6,
            'countrycodes': 'us',
            'addressdetails': 1,
        }
        try:
            response = requests.get(
                'https://nominatim.openstreetmap.org/search',
                params=params,
                headers={'User-Agent': 'FuelRouteAPI/1.0'},
                timeout=8,
            )
            response.raise_for_status()
            results = []
            for r in response.json():
                if GeocodingService._is_coarse_result(r):
                    continue
                results.append({
                    'label': r.get('display_name', ''),
                    'lat': float(r['lat']),
                    'lng': float(r['lon']),
                })
            return Response(results)
        except Exception as e:
            return Response([], status=status.HTTP_503_SERVICE_UNAVAILABLE)


class FuelStationListView(APIView):
    """List all fuel stations with optional filtering"""
    
    def get(self, request):
        queryset = FuelStation.objects.all()
        
        # Optional filters
        state = request.query_params.get('state')
        if state:
            queryset = queryset.filter(state__iexact=state)
        
        # Only return stations with coordinates for mapping
        has_coords = request.query_params.get('has_coords')
        if has_coords == 'true':
            queryset = queryset.exclude(latitude__isnull=True).exclude(longitude__isnull=True)
        
        # Limit results
        limit = request.query_params.get('limit')
        if limit:
            try:
                queryset = queryset[:int(limit)]
            except ValueError:
                pass
        
        serializer = FuelStationSerializer(queryset, many=True)
        return Response(serializer.data)


class RouteCalculateView(APIView):
    """Calculate route with optimal fuel stops"""

    RESPONSE_CACHE_TTL = 600  # seconds

    @staticmethod
    def _response_cache_key(start_location, finish_location, start_lat, start_lng,
                            finish_lat, finish_lng, forced_station_ids, station_version, initial_fuel) -> str:
        parts = [
            start_location, finish_location,
            repr(start_lat), repr(start_lng), repr(finish_lat), repr(finish_lng),
            repr(sorted(forced_station_ids or [])),
            station_version,
            initial_fuel,
        ]
        return 'route:resp:' + hashlib.md5('|'.join(parts).encode('utf-8')).hexdigest()

    def post(self, request):
        serializer = RouteCalculateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        start_location = serializer.validated_data['start_location']
        finish_location = serializer.validated_data['finish_location']
        forced_station_ids = serializer.validated_data.get('forced_station_ids', [])
        initial_fuel = serializer.validated_data.get('initial_fuel', 'full')

        start_lat = serializer.validated_data.get('start_lat')
        start_lng = serializer.validated_data.get('start_lng')
        finish_lat = serializer.validated_data.get('finish_lat')
        finish_lng = serializer.validated_data.get('finish_lng')

        # Resolve any missing coordinates via geocoding, in parallel.
        if start_lat is None or start_lng is None:
            start_lat, start_lng = None, None
        if finish_lat is None or finish_lng is None:
            finish_lat, finish_lng = None, None

        warnings = []
        start_coords, finish_coords = self._resolve_coords(
            start_location, start_lat, start_lng,
            finish_location, finish_lat, finish_lng,
        )
        if start_coords is None or finish_coords is None:
            if not start_coords:
                warnings.append(f"Could not precisely locate '{start_location}'; using approximate coordinates.")
            if not finish_coords:
                warnings.append(f"Could not precisely locate '{finish_location}'; using approximate coordinates.")
            # Geocoding failure is the only case where we return early; handled below.

        if not start_coords:
            return Response(
                {'error': f'Could not geocode start location: {start_location}', 'warnings': warnings},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not finish_coords:
            return Response(
                {'error': f'Could not geocode finish location: {finish_location}', 'warnings': warnings},
                status=status.HTTP_400_BAD_REQUEST
            )

        start_lat, start_lng = start_coords
        finish_lat, finish_lng = finish_coords

        # Reject trips that can never be driven by road (cross-ocean) with a clear
        # message before spending time on OSRM / the optimizer.
        land_error = RoutingService.land_connection_error(
            start_lat, start_lng, finish_lat, finish_lng
        )
        if land_error:
            return Response(
                {'error': land_error, 'warnings': warnings},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        # Station data is static; include its identity in the cache key so a
        # dataset reload naturally invalidates cached responses.
        station_version = FuelOptimizationService.stations_version()

        cache_key = self._response_cache_key(
            start_location, finish_location, start_lat, start_lng,
            finish_lat, finish_lng, forced_station_ids, station_version, initial_fuel,
        )
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(orjson.loads(cached), status=status.HTTP_201_CREATED)

        try:
            response_data = self._calculate_response(
                start_location, finish_location, start_lat, start_lng,
                finish_lat, finish_lng, forced_station_ids, warnings, initial_fuel,
            )
        except RoutingServiceError as e:
            return Response(
                {
                    'error': (
                        'No road route exists between these locations: '
                        f'{e.osrm_message or "the points are not connected by roads."}'
                    ),
                    'warnings': warnings,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        if response_data is None:
            return Response(
                {'error': 'Could not calculate route', 'warnings': warnings},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        cache.set(cache_key, orjson.dumps(response_data), timeout=self.RESPONSE_CACHE_TTL)
        return Response(response_data, status=status.HTTP_201_CREATED)

    @staticmethod
    def _resolve_coords(start_location, start_lat, start_lng, finish_location, finish_lat, finish_lng):
        """Resolve start/finish coordinates, geocoding missing ones in parallel."""
        results = {'start': (start_lat, start_lng) if start_lat is not None else None,
                   'finish': (finish_lat, finish_lng) if finish_lat is not None else None}

        def geocode_task(location):
            coords = GeocodingService.geocode(location)
            if not coords:
                coords = GeocodingService.geocode_lenient(location)
            return coords

        tasks = {}
        if results['start'] is None:
            tasks['start'] = start_location
        if results['finish'] is None:
            tasks['finish'] = finish_location

        if tasks:
            with ThreadPoolExecutor(max_workers=len(tasks)) as executor:
                futures = {executor.submit(geocode_task, loc): name for name, loc in tasks.items()}
                for fut in as_completed(futures):
                    name = futures[fut]
                    try:
                        results[name] = fut.result()
                    except Exception:
                        results[name] = None

        return results['start'], results['finish']

    def _calculate_response(self, start_location, finish_location, start_lat, start_lng,
                            finish_lat, finish_lng, forced_station_ids, warnings, initial_fuel):
        """The full, expensive route calculation. Returns a response dict or None."""
        # Get route from OSRM
        route_data = RoutingService.get_route(start_lng, start_lat, finish_lng, finish_lat)

        if not route_data:
            return None

        # Get fuel stations with coordinates
        fuel_stations = FuelStation.objects.exclude(
            latitude__isnull=True
        ).exclude(
            longitude__isnull=True
        )

        fuel_stations_list = list(fuel_stations)

        # Calculate initial range based on fuel level
        initial_range_miles = FuelOptimizationService.VEHICLE_RANGE_MILES
        if initial_fuel == 'half':
            initial_range_miles = FuelOptimizationService.VEHICLE_RANGE_MILES / 2
        elif initial_fuel == 'empty':
            initial_range_miles = 0

        total_distance_miles = FuelOptimizationService.meters_to_miles(route_data.get('distance', 0))

        # Check if trip is possible even before finding fuel stops
        if initial_range_miles == 0 and total_distance_miles > 0:
            warnings.append("Starting with empty tank - must refuel at start location. No fuel stations at exact start point.")

        # Find optimal fuel stops. If the user forced specific stations (from the
        # suggestion list), those are included in the plan.
        fuel_stops_data = FuelOptimizationService.find_fuel_stops(
            route_data, fuel_stations_list, forced_station_ids=forced_station_ids, initial_range_miles=initial_range_miles
        )

        # If initial fuel is empty and we couldn't find a station at start, add a warning
        if initial_fuel == 'empty' and fuel_stops_data:
            first_stop_distance = fuel_stops_data[0]['distance_from_start']
            if first_stop_distance > 5:  # More than 5 miles from start
                warnings.append(f"Warning: First fuel stop is {first_stop_distance:.1f} miles from start. Starting with empty tank may not be feasible.")

        # Validate that the trip is possible with the given fuel stops
        validation_warnings = self._validate_trip_feasibility(
            fuel_stops_data, total_distance_miles, initial_range_miles, initial_fuel
        )
        warnings.extend(validation_warnings)

        # Build a suggestion list of nearby pumps (from the provided dataset only)
        # that are NOT already used as stops, with the detour time/cost they would
        # add to the trip. This lets the UI offer alternatives when the route has
        # no stations directly on it.
        suggestions = FuelOptimizationService.find_suggestions(
            route_data,
            fuel_stations_list,
            [s['station'].opis_id for s in fuel_stops_data],
        )

        # If there are fuel stops, re-route through them so the drawn route passes
        # through every station and the driving distance / fuel cost accounts for
        # the miles required to detour off the highway and back.
        if fuel_stops_data:
            waypoints = [(start_lng, start_lat)]
            for stop in fuel_stops_data:
                st = stop['station']
                waypoints.append((float(st.longitude), float(st.latitude)))
            waypoints.append((finish_lng, finish_lat))

            actual_route = RoutingService.get_route_via_waypoints(waypoints)
            if actual_route:
                legs = actual_route['legs']
                # Safety: if any driven segment between consecutive waypoints
                # exceeds the vehicle range (the detour may have added miles),
                # fall back to the original projected route instead.
                max_leg_miles = max(leg['distance'] / 1609.34 for leg in legs)
                if max_leg_miles <= FuelOptimizationService.VEHICLE_RANGE_MILES + 1:
                    route_data = actual_route
                    # leg[i] is the driven segment waypoint i -> waypoint i+1.
                    # Waypoint indices: 0=start, 1..N=fuel stops, N+1=finish.
                    cumulative_m = 0.0
                    stop_distances_m = []
                    for leg in legs:
                        cumulative_m += leg['distance']
                        stop_distances_m.append(cumulative_m)

                    updated_stops = []
                    total_cost = 0.0
                    total_gallons = 0.0
                    for i, stop in enumerate(fuel_stops_data):
                        # Stop i is waypoint i+1, reached after legs[0..i]
                        dist_m = stop_distances_m[i]
                        # Fuel bought at this stop covers the NEXT leg (to the next
                        # stop, or to the destination for the last stop).
                        next_leg_m = legs[i + 1]['distance']
                        gallons = next_leg_m / 1609.34 / FuelOptimizationService.VEHICLE_MPG
                        cost = gallons * float(stop['station'].retail_price)

                        updated_stops.append({
                            'station': stop['station'],
                            'sequence': stop['sequence'],
                            'distance_from_start': round(dist_m / 1609.34, 2),
                            'gallons_needed': round(gallons, 2),
                            'cost': round(cost, 2),
                        })
                        total_cost += cost
                        total_gallons += gallons
                    fuel_stops_data = updated_stops

        # Create route request record
        route_request = RouteRequest.objects.create(
            start_location=start_location,
            finish_location=finish_location,
            start_lat=start_lat,
            start_lng=start_lng,
            finish_lat=finish_lat,
            finish_lng=finish_lng,
        )
        
        # Create fuel stop records
        total_cost = 0
        total_gallons = 0
        
        for stop_data in fuel_stops_data:
            fuel_stop = FuelStop.objects.create(
                route_request=route_request,
                fuel_station=stop_data['station'],
                sequence=stop_data['sequence'],
                distance_from_start=stop_data['distance_from_start'],
                gallons_needed=stop_data['gallons_needed'],
                cost=stop_data['cost'],
            )
            total_cost += float(stop_data['cost'])
            total_gallons += float(stop_data['gallons_needed'])
        
        # Calculate total distance
        total_distance_miles = FuelOptimizationService.meters_to_miles(route_data['distance'])
        
        # Prepare response
        response_data = {
            'id': route_request.id,
            'start_location': start_location,
            'finish_location': finish_location,
            'start_lat': float(start_lat),
            'start_lng': float(start_lng),
            'finish_lat': float(finish_lat),
            'finish_lng': float(finish_lng),
            'total_distance': round(total_distance_miles, 2),
            'total_cost': round(total_cost, 2),
            'total_gallons': round(total_gallons, 2),
            'duration_seconds': round(float(route_data.get('duration', 0)), 2),
            'warnings': warnings,
            'route_geometry': route_data['geometry'],
            'fuel_stops': [
                {
                    'sequence': stop['sequence'],
                    'station': {
                        'opis_id': stop['station'].opis_id,
                        'name': stop['station'].name,
                        'address': stop['station'].address,
                        'city': stop['station'].city,
                        'state': stop['station'].state,
                        'retail_price': float(stop['station'].retail_price),
                        'latitude': float(stop['station'].latitude) if stop['station'].latitude else None,
                        'longitude': float(stop['station'].longitude) if stop['station'].longitude else None,
                    },
                    'distance_from_start': float(stop['distance_from_start']),
                    'gallons_needed': float(stop['gallons_needed']),
                    'cost': float(stop['cost']),
                }
                for stop in fuel_stops_data
            ],
            'suggestions': [
                {
                    'station': {
                        'opis_id': sug['station'].opis_id,
                        'name': sug['station'].name,
                        'address': sug['station'].address,
                        'city': sug['station'].city,
                        'state': sug['station'].state,
                        'retail_price': float(sug['station'].retail_price),
                        'latitude': float(sug['station'].latitude) if sug['station'].latitude else None,
                        'longitude': float(sug['station'].longitude) if sug['station'].longitude else None,
                    },
                    'off_route_miles': round(sug['off_route_miles'], 1),
                    'mile_marker': round(sug['mile_marker'], 1),
                    'detour_miles': round(sug['detour_miles'], 1),
                    'detour_minutes': round(sug['detour_minutes'], 1),
                    'detour_cost': round(sug['detour_cost'], 2),
                    'nearest_lat': sug.get('nearest_lat'),
                    'nearest_lng': sug.get('nearest_lng'),
                }
                for sug in suggestions
            ],
            'created_at': route_request.created_at,
        }
        
        return response_data

    def _validate_trip_feasibility(self, fuel_stops_data, total_distance_miles, initial_range_miles, initial_fuel):
        """Validate that the trip is feasible with the given fuel stops and initial fuel."""
        warnings = []
        
        if not fuel_stops_data:
            # No fuel stops - check if we can reach destination on initial fuel
            if total_distance_miles > initial_range_miles:
                warnings.append(f"Trip distance ({total_distance_miles:.1f} mi) exceeds initial range ({initial_range_miles:.1f} mi). Trip may not be possible.")
            return warnings
        
        # Check first leg from start to first stop
        first_stop_distance = fuel_stops_data[0]['distance_from_start']
        if first_stop_distance > initial_range_miles:
            warnings.append(f"First fuel stop is {first_stop_distance:.1f} mi from start, but initial range is only {initial_range_miles:.1f} mi. Cannot reach first stop.")
        
        # Check each leg between stops
        for i in range(len(fuel_stops_data) - 1):
            current_stop = fuel_stops_data[i]
            next_stop = fuel_stops_data[i + 1]
            leg_distance = next_stop['distance_from_start'] - current_stop['distance_from_start']
            if leg_distance > FuelOptimizationService.VEHICLE_RANGE_MILES:
                warnings.append(f"Leg from stop {current_stop['sequence']} to stop {next_stop['sequence']} is {leg_distance:.1f} mi, exceeding vehicle range ({FuelOptimizationService.VEHICLE_RANGE_MILES} mi).")
        
        # Check final leg from last stop to destination
        last_stop = fuel_stops_data[-1]
        final_leg = total_distance_miles - last_stop['distance_from_start']
        if final_leg > FuelOptimizationService.VEHICLE_RANGE_MILES:
            warnings.append(f"Final leg from last stop to destination is {final_leg:.1f} mi, exceeding vehicle range ({FuelOptimizationService.VEHICLE_RANGE_MILES} mi).")
        
        # Check if initial fuel is empty and there's no station at/near start
        if initial_fuel == 'empty' and first_stop_distance > 1:
            warnings.append(f"Starting with empty tank but nearest fuel stop is {first_stop_distance:.1f} mi away. Consider starting with at least some fuel.")
        
        return warnings


class RouteHistoryView(APIView):
    """Get history of route requests"""
    
    def get(self, request):
        routes = RouteRequest.objects.prefetch_related('fuel_stops__fuel_station').all()[:50]
        serializer = RouteRequestSerializer(routes, many=True)
        return Response(serializer.data)