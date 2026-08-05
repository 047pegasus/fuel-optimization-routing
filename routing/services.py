import requests
import logging
import time
import hashlib
from typing import Optional, Tuple, List, Dict, TYPE_CHECKING
from django.conf import settings
from django.core.cache import cache
from django.contrib.gis.geos import LineString, Point
from django.db.models import Max

if TYPE_CHECKING:
    from routing.models import FuelStation

logger = logging.getLogger(__name__)


class GeocodingService:
    """Service for geocoding addresses using Nominatim (OpenStreetMap)"""
    
    BASE_URL = "https://nominatim.openstreetmap.org/search"
    
    STATE_CODES = {
        'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
        'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
        'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
        'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
        'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY',
        'DC',
    }

    # Approximate state centroids used as a last-resort fallback so that any
    # US location still produces a routable point instead of an error.
    STATE_CENTROIDS = {
        'AL': (32.807, -86.979), 'AK': (64.068, -152.278), 'AZ': (34.169, -111.931),
        'AR': (34.970, -92.373), 'CA': (37.184, -119.469), 'CO': (39.113, -105.359),
        'CT': (41.603, -72.758), 'DE': (39.008, -75.534), 'FL': (28.630, -82.450),
        'GA': (33.041, -83.455), 'HI': (20.461, -157.507), 'ID': (44.068, -114.742),
        'IL': (40.041, -89.196), 'IN': (40.074, -86.390), 'IA': (42.011, -93.210),
        'KS': (38.500, -98.381), 'KY': (37.526, -85.263), 'LA': (31.245, -92.293),
        'ME': (45.254, -69.239), 'MD': (39.290, -76.628), 'MA': (42.259, -71.573),
        'MI': (44.315, -85.602), 'MN': (46.281, -94.306), 'MS': (32.741, -89.679),
        'MO': (38.456, -92.288), 'MT': (47.052, -109.634), 'NE': (41.493, -99.901),
        'NV': (39.329, -116.634), 'NH': (43.678, -71.565), 'NJ': (40.058, -74.406),
        'NM': (34.521, -106.240), 'NY': (42.954, -75.527), 'NC': (35.760, -79.019),
        'ND': (47.528, -99.784), 'OH': (40.173, -82.893), 'OK': (35.588, -97.494),
        'OR': (43.804, -120.554), 'PA': (40.794, -77.611), 'RI': (41.676, -71.556),
        'SC': (33.837, -81.164), 'SD': (44.353, -99.764), 'TN': (35.748, -86.125),
        'TX': (31.390, -99.173), 'UT': (39.321, -111.093), 'VT': (44.046, -72.710),
        'VA': (37.431, -78.656), 'WA': (47.401, -120.527), 'WV': (38.491, -80.614),
        'WI': (44.256, -89.638), 'WY': (43.076, -107.290), 'DC': (38.907, -77.036),
    }

    @classmethod
    def _extract_state_code(cls, address: str) -> Optional[str]:
        """Pull a 2-letter state code out of an address string, if present."""
        for part in [p.strip().upper() for p in address.split(',') if p.strip()]:
            if part in cls.STATE_CODES:
                return part
        for word in address.upper().split():
            word = word.strip('.,;')
            if word in cls.STATE_CODES:
                return word
        return None
    
    @classmethod
    def geocode(cls, address: str) -> Optional[Tuple[float, float]]:
        """
        Geocode an address to latitude and longitude.
        Returns (lat, lng) or None if not found.
        """
        # Check cache first - use hash to avoid special characters in key
        cache_key = f"geocode:{hashlib.md5(address.encode()).hexdigest()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached
        
        # Try multiple strategies - prioritize city/state over full address
        strategies = [
            cls._extract_city_state(address),  # City, State - most reliable
            cls._extract_city_state_full(address),  # Full city, state, USA
            address,  # Full address as last resort
        ]
        
        for strategy in strategies:
            if not strategy:
                continue
                
            params = {
                'q': strategy,
                'format': 'json',
                'limit': 5,
                'countrycodes': 'us',
                'addressdetails': 1,
            }
            headers = {
                'User-Agent': 'FuelRouteAPI/1.0'
            }
            
            try:
                response = requests.get(cls.BASE_URL, params=params, headers=headers, timeout=10)
                response.raise_for_status()
                data = response.json()
                
                if data:
                    for result in data:
                        lat = float(result['lat'])
                        lng = float(result['lon'])
                        
                        if not cls._is_valid_us_coordinate(lat, lng):
                            continue
                        # Reject coarse administrative results (whole states/countries/
                        # counties) that Nominatim returns as fallbacks - these are not
                        # specific enough to represent a fuel station location.
                        if cls._is_coarse_result(result):
                            logger.debug(f"Skipping coarse result for '{strategy}': {result.get('display_name', '')[:60]}")
                            continue
                        
                        coords = (lat, lng)
                        cache.set(cache_key, coords, timeout=86400)
                        return coords
            except Exception as e:
                logger.error(f"Geocoding error for '{strategy}': {e}")
            
            time.sleep(0.5)
        
        cache.set(cache_key, None, timeout=3600)
        return None

    @classmethod
    def geocode_lenient(cls, address: str) -> Optional[Tuple[float, float]]:
        """
        Best-effort geocoding for unknown/typo'd locations. Never intended to
        reject a plausible US query: falls back to accepting coarse results and
        finally to a state centroid so that a route can always be produced.
        Returns (lat, lng) or None only when no US state could be identified.
        """
        cache_key = f"geocode_lenient:{hashlib.md5(address.encode()).hexdigest()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        strategies = [
            cls._extract_city_state(address),
            cls._extract_city_state_full(address),
            address,
        ]

        # Strategy 1: a real city/state lookup but relax the coarse filter so
        # county/region-level hits are accepted.
        for strategy in strategies:
            if not strategy:
                continue
            params = {
                'q': strategy,
                'format': 'json',
                'limit': 3,
                'countrycodes': 'us',
                'addressdetails': 1,
            }
            try:
                response = requests.get(cls.BASE_URL, params=params, headers={'User-Agent': 'FuelRouteAPI/1.0'}, timeout=10)
                response.raise_for_status()
                data = response.json()
                if data:
                    for result in data:
                        lat = float(result['lat'])
                        lng = float(result['lon'])
                        if not cls._is_valid_us_coordinate(lat, lng):
                            continue
                        coords = (lat, lng)
                        cache.set(cache_key, coords, timeout=86400)
                        return coords
            except Exception as e:
                logger.error(f"Lenient geocoding error for '{strategy}': {e}")
            time.sleep(0.5)

        # Strategy 2: state-centroid fallback (e.g. "Somewhere, TX").
        state = cls._extract_state_code(address)
        if state and state in cls.STATE_CENTROIDS:
            lat, lng = cls.STATE_CENTROIDS[state]
            coords = (lat, lng)
            cache.set(cache_key, coords, timeout=86400)
            return coords

        cache.set(cache_key, None, timeout=3600)
        return None

    @classmethod
    def geocode_any(cls, address: str) -> Optional[Tuple[float, float]]:
        """Strict geocoding first, then a lenient fallback so routing never fails."""
        coords = cls.geocode(address)
        if coords:
            return coords
        return cls.geocode_lenient(address)

    @classmethod
    def _is_coarse_result(cls, result: Dict) -> bool:
        """Check if a Nominatim result is too coarse (state/country/county boundary)."""
        addresstype = (result.get('addresstype') or '').lower()
        type_ = (result.get('type') or '').lower()
        address = result.get('address') or {}
        
        if addresstype in ('state', 'country', 'county', 'province', 'region', 'suburb'):
            return True
        # Nominatim labels cities as type='administrative', so only treat it as
        # coarse when addresstype is also a boundary that isn't a real place.
        if addresstype in ('state', 'country', 'county'):
            return True
        # If the address details contain no place-level component (only state/country),
        # the result is a coarse fallback.
        place_keys = {'city', 'town', 'village', 'hamlet', 'municipality',
                      'suburb', 'neighbourhood', 'borough', 'locality'}
        if address and not any(k in address for k in place_keys):
            return True
        return False

    @classmethod
    def _is_valid_us_coordinate(cls, lat: float, lng: float) -> bool:
        """Check if coordinate is within continental US bounds and not a known fallback"""
        # Continental US bounds (approximate)
        if not (24.0 <= lat <= 50.0 and -125.0 <= lng <= -66.0):
            return False
        
        # Known fallback coordinates from Nominatim (when it can't find exact location)
        fallbacks = [
            (34.681632, -86.845687),
            (31.891222, -102.346983),
            (31.891316, -102.344039),
        ]
        
        for fb_lat, fb_lng in fallbacks:
            if abs(lat - fb_lat) < 0.01 and abs(lng - fb_lng) < 0.01:
                return False
        
        return True
    
    @classmethod
    def _extract_city_state(cls, address: str) -> Optional[str]:
        """Extract 'City, State' from address. Handles 'City, State, USA' and 'City, State'."""
        parts = [p.strip() for p in address.split(',') if p.strip()]
        if len(parts) >= 3:
            # Format like "City, State, USA" or "City, County, State"
            # Drop trailing country qualifiers
            if parts[-1].upper() in ('USA', 'US', 'UNITED STATES', 'UNITED STATES OF AMERICA'):
                parts = parts[:-1]
            if len(parts) >= 2:
                # Second-to-last part (State or County) + check for two-letter state code
                candidate = parts[-1]
                if candidate.upper() in cls.STATE_CODES:
                    return f"{parts[-2]}, {candidate}"
                if len(parts) >= 3 and parts[-2].upper() in cls.STATE_CODES:
                    return f"{parts[-3]}, {parts[-2]}"
        if len(parts) >= 2:
            return f"{parts[-2]}, {parts[-1]}"
        return None
    
    @classmethod
    def _extract_city_state_full(cls, address: str) -> Optional[str]:
        """Extract city, state with USA"""
        cs = cls._extract_city_state(address)
        if cs:
            return f"{cs}, USA"
        return None


class RoutingServiceError(Exception):
    """Raised when OSRM cannot compute a route or returns an error status.

    Carries the upstream code/message so the API can surface a clear reason.
    """

    def __init__(self, code: str, message: str):
        self.code = code
        self.osrm_code = code
        self.osrm_message = message
        super().__init__(message)


class RoutingService:
    """Service for getting routes using OSRM (Open Source Routing Machine)"""
    
    # Using the public OSRM demo server - for production, self-host
    BASE_URL = "https://router.project-osrm.org/route/v1/driving"

    OSRM_CACHE_TTL = 86400  # 24h: route geometry is deterministic for given waypoints

    # Approximate continent classification by lat/lng. Used only to produce a
    # friendly error for trips that can never be driven by road (e.g. across an
    # ocean), since OSRM either returns 'NoRoute' or a nonsensical route for them.
    CONTINENT = {
        'north_america': (-170, -52, 7, 72),     # (min_lng, max_lng, min_lat, max_lat) — includes Alaska
        'south_america': (-82, -34, -56, 12),
        'europe': (-31, 40, 36, 72),
        'asia': (40, 180, 8, 72),
        'africa': (-20, 52, -36, 38),
        'oceania': (110, 180, -48, -9),
    }

    @classmethod
    def classify_continent(cls, lat: float, lng: float) -> Optional[str]:
        """Best-effort continent for a coordinate, or None if unclassifiable."""
        for name, (min_lng, max_lng, min_lat, max_lat) in cls.CONTINENT.items():
            if min_lng <= lng <= max_lng and min_lat <= lat <= max_lat:
                return name
        return None

    @classmethod
    def land_connection_error(cls, lat1: float, lng1: float, lat2: float, lng2: float) -> Optional[str]:
        """
        Return a user-facing error string if the two points cannot be connected
        by road, else None.

        Continents are grouped by road connectivity (Afro-Eurasia is one
        landmass). Two unambiguous, impossible cases are rejected here:
        - Points on different landmasses separated by ocean (e.g. Europe to
          North America, Oceania to anywhere).
        - North America <-> South America: the Pan-American Highway is physically
          interrupted by the Darién Gap, so no continuous road route exists.
        All other cases return None and are left to OSRM to decide.
        """
        c1 = cls.classify_continent(lat1, lng1)
        c2 = cls.classify_continent(lat2, lng2)
        if c1 is None or c2 is None or c1 == c2:
            return None

        names = {
            'north_america': 'North America', 'south_america': 'South America',
            'europe': 'Europe', 'asia': 'Asia', 'africa': 'Africa', 'oceania': 'Oceania',
        }

        americas = {'north_america', 'south_america'}
        if c1 in americas and c2 in americas:
            return (
                f"No road route exists between {names[c1]} and {names[c2]}: the "
                "Pan-American Highway is interrupted by the Darién Gap, so there "
                "is no continuous road connecting the two continents."
            )

        # Groups of continents connected by continuous roads (Afro-Eurasia).
        afro_eurasia = {'europe', 'asia', 'africa'}
        if c1 in afro_eurasia and c2 in afro_eurasia:
            return None  # Connected by land; let OSRM decide.

        return (
            f"No road route exists between {names.get(c1, c1)} and {names.get(c2, c2)}: "
            "trucks cannot travel between these locations by road (they are separated by ocean)."
        )

    @classmethod
    def get_route(cls, start_lng: float, start_lat: float, finish_lng: float, finish_lat: float) -> Optional[Dict]:
        """
        Get route from OSRM.
        Returns route geometry, distance, duration, etc.
        """
        return cls.get_route_via_waypoints([(start_lng, start_lat), (finish_lng, finish_lat)])

    @classmethod
    def get_route_via_waypoints(cls, waypoints: List[Tuple[float, float]]) -> Optional[Dict]:
        """
        Get a route from OSRM that passes through every waypoint in order.
        Each waypoint is (lng, lat). The route geometry passes through each
        waypoint and the returned legs contain per-segment distances, so
        driving through fuel stops (and their detour miles) is accounted for.
        """
        if not waypoints or len(waypoints) < 2:
            return None

        cache_key = 'osrm:route:' + hashlib.md5(
            repr([(round(lng, 5), round(lat, 5)) for lng, lat in waypoints]).encode('utf-8')
        ).hexdigest()
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        coords = ";".join(f"{lng},{lat}" for lng, lat in waypoints)
        url = f"{cls.BASE_URL}/{coords}"
        params = {
            'overview': 'full',
            'geometries': 'geojson',
            'steps': 'true',
            'annotations': 'false',
        }

        try:
            response = requests.get(url, params=params, timeout=20)
            response.raise_for_status()
            data = response.json()

            if data['code'] == 'Ok' and data['routes']:
                route = data['routes'][0]
                result = {
                    'distance': route['distance'],  # meters
                    'duration': route['duration'],  # seconds
                    'geometry': route['geometry'],  # GeoJSON LineString through all waypoints
                    'legs': route.get('legs', []),
                    'waypoint_count': len(waypoints),
                }
                cache.set(cache_key, result, timeout=cls.OSRM_CACHE_TTL)
                return result

            # OSRM responded but could not compute a route (e.g. 'NoRoute' when
            # the points are separated by ocean / continents). Surface the real
            # reason instead of returning None -> a generic 500.
            raise RoutingServiceError(
                data.get('code', 'Error'),
                data.get('message') or f"OSRM could not compute a route (code: {data.get('code', 'Error')})",
            )
        except RoutingServiceError:
            raise
        except requests.HTTPError as e:
            # OSRM returned a non-2xx (e.g. HTTP 400 InvalidQuery when a point
            # is off the road network, like an island). Surface its reason.
            code = message = None
            try:
                err_data = e.response.json()
                code = err_data.get('code')
                message = err_data.get('message')
            except Exception:
                pass
            raise RoutingServiceError(
                code or 'HTTPError',
                message or f"OSRM routing service error (HTTP {e.response.status_code if e.response is not None else 'unknown'})",
            )
        except Exception as e:
            logger.error(f"Routing error (waypoints): {e}")

        return None


class FuelOptimizationService:
    """Service for finding optimal fuel stops along a route.

    Spatial indexing / corridor queries are delegated to PostGIS (Django ORM).
    """

    VEHICLE_RANGE_MILES = 500
    VEHICLE_MPG = 10
    SEARCH_RADIUS_MILES = 100
    MIN_STOP_SPACING_MILES = 100

    @classmethod
    def meters_to_miles(cls, meters: float) -> float:
        return meters / 1609.34

    @classmethod
    def miles_to_meters(cls, miles: float) -> float:
        return miles * 1609.34

    @classmethod
    def haversine_distance(cls, lat1: float, lng1: float, lat2: float, lng2: float) -> float:
        """Calculate distance between two points in miles (fallback / sanity check)."""
        from math import radians, sin, cos, sqrt, atan2
        R = 3958.8  # Earth radius in miles
        dlat = radians(lat2 - lat1)
        dlng = radians(lng2 - lng1)
        a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng/2)**2
        c = 2 * atan2(sqrt(a), sqrt(1-a))
        return R * c

    @classmethod
    def stations_version(cls) -> str:
        """Short fingerprint of the station dataset (count + max opis_id)."""
        try:
            from routing.models import FuelStation
            count = FuelStation.objects.count()
            max_id = FuelStation.objects.aggregate(m=Max('opis_id'))['m']
            return f"{count}:{max_id}"
        except Exception:
            return "unknown"

    @classmethod
    def _build_route_line(cls, coordinates: List[List[float]]) -> Optional[LineString]:
        """Build a GEOS LineString (lng, lat) from the route coordinates."""
        points = [Point(lng, lat, srid=4326) for lng, lat in coordinates]
        if len(points) < 2:
            return None
        return LineString(points, srid=4326)

    @classmethod
    def _project_point_to_route(cls, line: LineString, point: Point,
                                total_miles: float) -> Tuple[float, float]:
        """
        Project a point onto the route line.

        Returns (mile_marker_along_route, off_route_distance_in_miles).
        Uses GEOS project()/interpolate() to get the exact mile marker, then
        haversine for the (true, in-miles) off-route distance.
        """
        line_length = line.length
        if line_length <= 0:
            first = line[0]
            return 0.0, cls.haversine_distance(point.y, point.x, first.y, first.x)
        dist_along = line.project(point)
        frac = dist_along / line_length
        mile_marker = frac * total_miles
        nearest = line.interpolate(dist_along)
        off_route = cls.haversine_distance(point.y, point.x, nearest.y, nearest.x)
        return mile_marker, off_route

    @classmethod
    def _route_buffer_stations(cls, line: LineString, total_miles: float,
                               search_radius_miles: float) -> List[Dict]:
        """
        Find stations within a corridor around the route using PostGIS.

        Uses ST_DWithin against the route line (buffered corridor) plus an exact
        projection of the matching stations. Returns candidate dicts.
        """
        from routing.models import FuelStation

        # PostGIS corridor query: stations within search_radius of the route line.
        buffer_m = cls.miles_to_meters(search_radius_miles)
        qs = FuelStation.objects.filter(
            location__isnull=False
        ).filter(
            location__dwithin=(line, buffer_m)
        )

        candidates = []
        for s in qs:
            point = s.location
            mile_marker, off_route = cls._project_point_to_route(line, point, total_miles)
            if off_route > search_radius_miles:
                continue
            candidates.append({
                'mile_marker': mile_marker,
                'off_route': off_route,
                'price': float(s.retail_price),
                'station': s,
            })
        return candidates

    @classmethod
    def _project_station_to_route(cls, line: LineString, station_lat: float,
                                  station_lng: float, total_miles: float) -> Optional[Tuple[float, float]]:
        """Project a station point onto the route line (GEOS)."""
        point = Point(station_lng, station_lat, srid=4326)
        return cls._project_point_to_route(line, point, total_miles)

    @classmethod
    def _nearest_route_point(cls, line: LineString, point: Point) -> Tuple[float, float]:
        """Return the (lat, lng) of the closest point on the route line to the given point."""
        if line.length <= 0:
            first = line[0]
            return first.y, first.x
        nearest = line.interpolate(line.project(point))
        return nearest.y, nearest.x

    @classmethod
    def _dynamic_programming(cls, stations: List[Dict], total_miles: float,
                             range_miles: float,
                             forced_station_ids: Optional[List[int]] = None,
                             initial_range_miles: float = None) -> List[Dict]:
        """
        Globally optimize fuel stop selection using dynamic programming.

        Model (departure pricing): at station i you buy just enough fuel to reach
        the next stop j, priced at station i's price.
          leg_cost(i -> j) = (marker_j - marker_i) / MPG * price_i

        dp[i] = minimum cost to finish the route from station i onward, where
        station i is the previous stop and we buy fuel here to reach a next stop.
          dp[i] = min over j reachable within range of
                  (marker_j - marker_i)/MPG * price_i + dp[j]
        with dp[dest] = 0. The first leg (mile 0 to the first stop) is covered by
        the full tank, so the answer is min over stations within range of the start.

        When forced_station_ids are given, the route is solved as independent
        segments separated by the forced stations so those stations are guaranteed
        to appear in the final plan (the user explicitly picked them from the
        suggestion list).
        """
        forced_station_ids = set(forced_station_ids or [])
        if not stations:
            return []

        if initial_range_miles is None:
            initial_range_miles = range_miles

        if total_miles <= initial_range_miles and not forced_station_ids:
            return []  # Destination reachable on initial fuel; no stops needed

        usable = [s for s in stations if 0 < s['mile_marker'] < total_miles]
        usable.sort(key=lambda s: (s['mile_marker'], s['price']))
        deduped = []
        for s in usable:
            if deduped and abs(deduped[-1]['mile_marker'] - s['mile_marker']) < 0.5:
                # Never drop a station the user explicitly forced onto the route.
                if s.get('forced'):
                    deduped.append(s)
                    continue
                if not deduped[-1].get('forced') and s['price'] < deduped[-1]['price']:
                    deduped[-1] = s
                continue
            deduped.append(s)
        usable = deduped

        if not usable:
            return []

        if forced_station_ids:
            # Run the standard DP first to get the optimal plan, then insert the
            # user-picked station(s) into that plan at their mile marker. This
            # keeps the rest of the plan intact and predictable instead of
            # re-optimizing every segment (which produced noisy chains of stops).
            path = cls._dp_optimal_path(usable, total_miles, range_miles, initial_range_miles=initial_range_miles)
            if not path:
                return []
            forced = [s for s in usable if s['station'].opis_id in forced_station_ids]
            forced.sort(key=lambda s: s['mile_marker'])
            for fs in forced:
                marker = fs['mile_marker']
                # Insert into the path in mile-marker order.
                if any(p['station'].opis_id == fs['station'].opis_id for p in path):
                    continue
                idx = 0
                while idx < len(path) and path[idx]['mile_marker'] < marker:
                    idx += 1
                path.insert(idx, fs)
            # Validate that every leg (including the new ones) fits in range.
            prev_marker = 0.0
            for p in path:
                if p['mile_marker'] - prev_marker > range_miles:
                    return []
                prev_marker = p['mile_marker']
            if total_miles - prev_marker > range_miles:
                return []
            return cls._build_stops_from_path(path, total_miles)

        n = len(usable)
        INF = float('inf')
        dp = [INF] * n
        next_stop = [-1] * n  # index of next stop in the optimal plan, or n for destination

        for i in range(n - 1, -1, -1):
            marker_i = usable[i]['mile_marker']
            price_i = usable[i]['price']
            best_cost = INF
            best_next = n  # destination
            for j in range(i + 1, n):
                marker_j = usable[j]['mile_marker']
                gap = marker_j - marker_i
                if gap > range_miles:
                    break
                if gap < cls.MIN_STOP_SPACING_MILES:
                    continue
                if dp[j] == INF:
                    continue
                cost = (gap / cls.VEHICLE_MPG) * price_i + dp[j]
                if cost < best_cost:
                    best_cost = cost
                    best_next = j
            if total_miles - marker_i <= range_miles:
                cost_to_finish = ((total_miles - marker_i) / cls.VEHICLE_MPG) * price_i
                if cost_to_finish < best_cost:
                    best_cost = cost_to_finish
                    best_next = n
            dp[i] = best_cost
            next_stop[i] = best_next

        # First leg is free (initial fuel), so start at the cheapest-reachable station.
        best_cost = INF
        start_idx = -1
        for i in range(n):
            if usable[i]['mile_marker'] > initial_range_miles:
                break
            if dp[i] < best_cost:
                best_cost = dp[i]
                start_idx = i

        if start_idx == -1:
            return []

        # Reconstruct the stop sequence
        path = []
        idx = start_idx
        while idx != -1 and idx != n:
            path.append(usable[idx])
            idx = next_stop[idx]

        return cls._build_stops_from_path(path, total_miles)

    @classmethod
    def _dp_optimal_path(cls, usable: List[Dict], total_miles: float,
                         range_miles: float, initial_range_miles: float = None) -> List[Dict]:
        """Run the backward DP and return the chosen station dicts in marker order."""
        if initial_range_miles is None:
            initial_range_miles = range_miles
        n = len(usable)
        INF = float('inf')
        dp = [INF] * n
        next_stop = [-1] * n

        for i in range(n - 1, -1, -1):
            marker_i = usable[i]['mile_marker']
            price_i = usable[i]['price']
            best_cost = INF
            best_next = n
            for j in range(i + 1, n):
                marker_j = usable[j]['mile_marker']
                gap = marker_j - marker_i
                if gap > range_miles:
                    break
                if gap < cls.MIN_STOP_SPACING_MILES:
                    continue
                if dp[j] == INF:
                    continue
                cost = (gap / cls.VEHICLE_MPG) * price_i + dp[j]
                if cost < best_cost:
                    best_cost = cost
                    best_next = j
            if total_miles - marker_i <= range_miles:
                cost_to_finish = ((total_miles - marker_i) / cls.VEHICLE_MPG) * price_i
                if cost_to_finish < best_cost:
                    best_cost = cost_to_finish
                    best_next = n
            dp[i] = best_cost
            next_stop[i] = best_next

        best_cost = INF
        start_idx = -1
        for i in range(n):
            if usable[i]['mile_marker'] > initial_range_miles:
                break
            if dp[i] < best_cost:
                best_cost = dp[i]
                start_idx = i
        if start_idx == -1:
            return []

        path = []
        idx = start_idx
        while idx != -1 and idx != n:
            path.append(usable[idx])
            idx = next_stop[idx]
        return path

    @classmethod
    def _build_stops_from_path(cls, path: List[Dict], total_miles: float) -> List[Dict]:
        """Convert a sequence of station dicts into the response stop format."""
        stops = []
        for pos, s in enumerate(path):
            next_marker = total_miles if pos == len(path) - 1 else path[pos + 1]['mile_marker']
            gallons_needed = (next_marker - s['mile_marker']) / cls.VEHICLE_MPG
            stops.append({
                'station': s['station'],
                'sequence': len(stops) + 1,
                'distance_from_start': round(s['mile_marker'], 2),
                'gallons_needed': round(gallons_needed, 2),
                'cost': round(gallons_needed * s['price'], 2),
            })
        return stops

    @classmethod
    def find_fuel_stops(cls, route_data: Dict, fuel_stations: List['FuelStation'],
                        forced_station_ids: Optional[List[int]] = None, initial_range_miles: float = None) -> List[Dict]:
        """
        Find optimal fuel stops along the route.

        Uses three optimizations:
          1. GEOS/PostGIS for route projection (mile markers + off-route distance)
          2. PostGIS spatial index (ST_DWithin) for the corridor station query
          3. Dynamic programming for a globally optimal (minimum total cost) refuel plan

        forced_station_ids: optional list of opis_ids that must appear as stops
        (used when the user picks a pump from the suggestion list).
        initial_range_miles: optional initial range in miles (default is VEHICLE_RANGE_MILES for full tank)
        """
        forced_station_ids = forced_station_ids or []
        if initial_range_miles is None:
            initial_range_miles = cls.VEHICLE_RANGE_MILES

        # Extract geometry from route data
        route_geometry = route_data.get('geometry', route_data)
        coordinates = route_geometry['coordinates']  # [[lng, lat], ...]

        # Build the GEOS route line (exact projection, no fixed-interval sampling)
        route_line = cls._build_route_line(coordinates)
        total_distance_miles = cls.meters_to_miles(route_data.get('distance', 0))

        if total_distance_miles <= initial_range_miles and not forced_station_ids:
            return []  # No fuel stops needed

        # === Optimization 1 & 2: PostGIS corridor query + exact projection ===
        candidates = []
        if route_line is not None:
            candidates = cls._route_buffer_stations(
                route_line, total_distance_miles, cls.SEARCH_RADIUS_MILES
            )

        if not candidates:
            return []

        # If the user forced specific stations, make sure they are in the candidate
        # pool so the DP can include them.
        if forced_station_ids:
            forced_ids = set(forced_station_ids)
            known_ids = {s.opis_id for s in fuel_stations}
            if forced_ids - known_ids:
                return []  # requested a station that does not exist in the dataset
            for s in fuel_stations:
                if s.opis_id in forced_ids:
                    if route_line is not None and s.location is not None:
                        result = cls._project_station_to_route(
                            route_line, s.location.y, s.location.x, total_distance_miles
                        )
                        if result is None:
                            continue
                        mile_marker, off_route = result
                    else:
                        continue
                    if 0 < mile_marker < total_distance_miles:
                        candidates.append({
                            'mile_marker': mile_marker,
                            'off_route': off_route,
                            'price': float(s.retail_price),
                            'station': s,
                            'forced': True,
                        })

        # === Optimization 3: dynamic programming for global optimum ===
        stops = cls._dynamic_programming(
            candidates, total_distance_miles, cls.VEHICLE_RANGE_MILES, forced_station_ids=forced_station_ids,
            initial_range_miles=initial_range_miles
        )

        return stops

    @classmethod
    def find_suggestions(cls, route_data: Dict, fuel_stations: List['FuelStation'],
                         used_opis_ids: Optional[List[int]] = None,
                         max_suggestions: int = 6) -> List[Dict]:
        """
        Find nearby pumps (only from the provided dataset) that are not already
        used as stops, and estimate how much extra time/miles/cost it would take
        to detour to each one. Used by the UI to offer alternative pumps.
        """
        used_opis_ids = set(used_opis_ids or [])

        route_geometry = route_data.get('geometry', route_data)
        coordinates = route_geometry['coordinates']

        route_line = cls._build_route_line(coordinates)
        total_distance_miles = cls.meters_to_miles(route_data.get('distance', 0))

        if route_line is None:
            return []

        # Gather a wider set of candidates (double the normal search radius so we
        # can still suggest pumps that are a moderate detour off the highway).
        candidates = cls._route_buffer_stations(
            route_line, total_distance_miles, cls.SEARCH_RADIUS_MILES * 2
        )

        suggestions = []
        for cand in candidates:
            s = cand['station']
            if s.opis_id in used_opis_ids:
                continue
            off_route = cand.get('off_route', 0.0)
            mile_marker = cand.get('mile_marker', 0.0)
            # Skip stations that project onto the very endpoints of the route
            # (they'd be at mile 0 / the destination and add no value).
            if not (0 < mile_marker < total_distance_miles):
                continue
            # Detour is roughly: off the highway to the pump, then back.
            detour_miles = off_route * 2
            # Estimate detour time at an average of 45 mph for the off-route portion.
            detour_minutes = (detour_miles / 45.0) * 60.0
            # Fuel spent on the detour at the station's price.
            detour_gallons = detour_miles / cls.VEHICLE_MPG
            detour_cost = detour_gallons * cand['price']
            # Closest point on the route line, used by the UI to draw a detour
            # segment from the main route to this pump.
            nearest_lat, nearest_lng = cls._nearest_route_point(route_line, s.location)
            suggestions.append({
                'station': s,
                'mile_marker': mile_marker,
                'off_route_miles': off_route,
                'detour_miles': detour_miles,
                'detour_minutes': detour_minutes,
                'detour_cost': detour_cost,
                'nearest_lat': round(nearest_lat, 6),
                'nearest_lng': round(nearest_lng, 6),
            })

        # Order by position along the route (mile marker) so the numbered markers
        # follow the driving direction. Sorting by off-route distance makes the
        # list look random when rendered on the map.
        suggestions.sort(key=lambda x: x['mile_marker'])
        return suggestions[:max_suggestions]