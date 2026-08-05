# FuelRoute — Fuel Stop Optimizer

This is a backend focused Django applicaiton (with a light frontend demonstration) for my assessment and this is to calculat the best route for the trucks based on fuel cost efficiency based on provided data for the fuel pumps.

The code I built assumes that the user provides a starting point and an edning point in the trip and also an optional parameter for the startiong fuel level which is to take into accoutn for more efficiency for the toute.

I have ensured sufficent dev notes in my app with the help of an AI LLM agent which read the codebase understood it and then added dev notes for better understanding.  

Given a start and destination (plus an optional starting fuel level), what my app does in the processing:

1. Geocodes the endpoints (Nominatim) or uses points picked on the map.
2. Asks **OSRM** for the driving route geometry. (could have used a route finding algo here but preferred to keep it simple, as OSRM is already built and comes pre optimized for computing routes)
3. Finds every fuel station within a corridor around the route using a **PostGIS
   `ST_DWithin`** query against a `geography(Point, 4326)` column.
4. Runs a **dynamic program** over the candidate stations to find the
   lowest-cost set of refuel stops that never exceeds the vehicle's range.
5. Re-routes *through* the chosen stops so detour miles are counted, then
   returns distance, time, fuel cost, stops, and nearby-pump suggestions (if the pump is not present on the route exactly and truck needs to be detoured far away to refuel, maybe becasue the pump is not even present in the pump data which we used).

---

## Running the Project (Docker)

**Prerequisites:** Docker + Docker Compose. Nothing else — GDAL/PostGIS live in
the container (your host doesn't need them).

```bash
cd fuel_route_api
docker compose up -d --build
```

Wait for the web container's startup sequence to finish, then open:

- **App UI:** http://localhost:8000

The container runs on boot:
`migrate --noinput` → `loaddata fuel_stations` → `backfill_locations` →
`collectstatic --noinput` → `gunicorn`.

**You can import the postman collection for testing the APIs which include all APIs for the project including the /calculate endpoint for the actual fuel optimized route calculation logic.**

Stop/rebuild:

```bash
docker compose down          # stop
docker compose down -v       # stop + wipe pgdata/redisdata volumes
docker compose up -d --build # rebuild after code changes
```

> **Note:** Because the app code is baked into the image, rebuild (`--build`)
> after editing Python/JS/CSS/templates.

> **No geocache to build.** The fuel-station fixture ships with all
> coordinates, so a fresh clone needs no geocoding and no cached data. Runtime
> geocoding (for typed endpoints) is cached automatically in Redis/LocMem; a
> stray local `cache/` folder is an unused artifact and can be deleted.

---

## Features

- Interactive Leaflet map with click-to-pick start/destination, swap, and
  autocomplete geocoding suggestions.
- Vehicle model: **500 mi range, 10 MPG** (configurable in code as per requirement recieved to me in the email).
- **Initial fuel level** selector: extra feature to check inital fuel presence if any to optimize the cost of the trip even more- full tank (500 mi), half (250 mi), or empty —
  empty tank correctly flags trips that can't reach a pump.
- **Globally optimal** stop selection via dynamic programming (not greedy).
- **Forced stations**: pick any suggested pump and it's added to the route;
  remove it again from the results panel.
- **Nearby pump suggestions** with estimated detour miles / time / cost, drawn
  on the map with orange detour segments against the green main route.
- PostGIS-powered spatial indexing (GIST) for fast corridor queries.
- Redis response + geocode + OSRM caching; orjson for fast JSON.

---

## Architecture

```
 Browser (Leaflet + vanilla JS)
        │  POST /api/route/calculate/
        ▼
 ┌─────────────────────────────┐
 │ Django (gunicorn, DRF)      │
 │  routing.views              │
 │   RouteCalculateView        │
 └─────────────┬───────────────┘
               │
       ┌───────┼────────────────────────────────┐
       ▼       ▼                                ▼
 ┌──────────┐ ┌──────────────┐         ┌─────────────────┐
 │ Nominatim│ │ OSRM router  │         │ routing.services│
 │ geocode  │ │ route/legs   │         │ FuelOptimization│
 └──────────┘ └──────────────┘         └────────┬────────┘
                                                │
                       ┌────────────────────────┼────────────────────┐
                       ▼                        ▼                    ▼
              ┌─────────────────┐       ┌──────────────┐    ┌────────────┐
              │ PostGIS (GIST)  │       │ Redis cache  │    │ SQLite/    │
              │ ST_DWithin      │       │ (optional)   │    │ locmem     │
              │ corridor query  │       └──────────────┘    └────────────┘
              └─────────────────┘
```

**Request flow (`RouteCalculateView.post`):**

1. Validate input via `RouteCalculateSerializer` (supports `start_lat/lng`,
   `finish_lat/lng` when the user picked points on the map).
2. Geocode any missing coordinates in parallel (`_resolve_coords` → Nominatim,
   with a lenient fallback to state centroids).
3. Build a response-cache key (includes the station dataset version, so a data
   reload invalidates stale responses) and check Redis.
4. Call `_calculate_response`:
   - `RoutingService.get_route()` → OSRM route geometry.
   - `FuelOptimizationService.find_fuel_stops()` → optimal stops (PostGIS
     corridor + dynamic programming).
   - `FuelOptimizationService.find_suggestions()` → nearby pumps not already
     used, with detour estimates and the closest on-route point.
   - If stops exist, re-route through them (`get_route_via_waypoints`) so the
     driving distance/cost includes the detour; per-leg range is safety-checked.
   - Persist `RouteRequest` + `FuelStop` rows; build the JSON response
     (rendered with orjson).
5. Cache the response for 10 minutes.

---

## API

All endpoints live under `/api/`.

### `POST /api/route/calculate/`

Body (all fields except `start_location`/`finish_location` optional):

```json
{
  "start_location": "New York, NY",
  "finish_location": "Chicago, IL",
  "start_lat": 40.7128,
  "start_lng": -74.006,
  "finish_lat": 41.8781,
  "finish_lng": -87.6298,
  "forced_station_ids": [71013],
  "initial_fuel": "full"
}
```

- `initial_fuel`: `full` (500 mi) | `half` (250 mi) | `empty` (0 mi).
- `forced_station_ids`: opis_ids of pumps that must appear as stops.
- Coordinates are used when provided (map-picked points); otherwise endpoints
  are geocoded.

Example:

```bash
curl -s -X POST http://localhost:8000/api/route/calculate/ \
  -H 'Content-Type: application/json' \
  -d '{"start_location":"New York, NY","finish_location":"Chicago, IL"}'
```

Response includes: `start/finish_*`, `total_distance` (mi), `total_cost`,
`total_gallons`, `duration_seconds`, `warnings`, `route_geometry` (GeoJSON),
`fuel_stops` (sequence, station, distance_from_start, gallons_needed, cost),
and `suggestions` (station, off_route_miles, detour_miles/minutes/cost,
`nearest_lat/lng`).

### `GET /api/stations/`

List stations, optionally filtered: `?state=NY`, `?has_coords=true`, `?limit=100`.

### `GET /api/location/suggest/?q=...`

Nominatim-backed autocomplete for the search boxes (US only, min 3 chars).

### `GET /api/route/history/`

Last 50 `RouteRequest`s with their fuel stops.

### Error responses

- `400` — invalid input or a location that couldn't be geocoded.
- `422` — a valid request with no possible driving route: cross-ocean trips
  (different continents), North America ↔ South America (Darién Gap), or
  points off the road network (e.g. an island with no road connection). The
  response body has `{"error": "<reason>", "warnings": [...]}`.
- `500` — an unexpected routing/optimizer failure (the OSRM service itself is
  unreachable).

---

## Data Model

- **FuelStation** — `opis_id` (unique), `name`, `address`, `city`, `state`,
  `rack_id`, `retail_price`, `location` (`geography(Point,4326)` + GIST index),
  `latitude`/`longitude` (source columns).
- **RouteRequest** — endpoint strings + coords, `start_point`/`finish_point`
  (geography points), timestamps.
- **FuelStop** — FK to a `RouteRequest` and a `FuelStation`, `sequence`,
  `distance_from_start`, `gallons_needed`, `cost`.
---

## How the Optimization Works

`FuelOptimizationService` (in `routing/services.py`):

1. **Corridor query (PostGIS):** build a GEOS `LineString` from the OSRM
   geometry, then query stations within `SEARCH_RADIUS_MILES` (100) of the line:

   ```python
   FuelStation.objects.filter(
       location__isnull=False
   ).filter(location__dwithin=(line, buffer_m))
   ```

   `dwithin` compiles to `ST_DWithin(...)` plus a `&&` bounding-box prefilter
   that uses the GIST index (`fuel_stations_location_b6832718_id`).

2. **Projection (GEOS):** each candidate is projected onto the route line with
   `line.project(point)` / `line.interpolate(...)` to get its exact **mile
   marker** along the route and its **off-route distance** in miles.

3. **Dynamic programming (`_dynamic_programming`):** with "departure pricing",
   the cost of driving from station *i* to the next stop *j* is
   `(marker_j − marker_i) / MPG × price_i`. Working backwards from the
   destination, `dp[i]` = minimum cost to finish from station *i* onward,
   choosing the cheapest reachable next stop within `VEHICLE_RANGE_MILES`. The
   first leg is covered by the initial tank, so the answer is the cheapest
   reachable first station. Forced stations are inserted into the optimal path
   and every resulting leg is range-checked.

4. **Re-route:** if stops exist, OSRM is called again with the stops as
   waypoints so the returned distance/duration and per-leg fuel math include the
   detour off the highway.

---

## Edge Cases & Failure Handling

The major edge cases I handled across the applicaiton are these and I want to highlight them because I think they are really important in such a system to be handled properly.

### Routing & connectivity (impossible trips)

- **Cross-ocean trips** (e.g. Europe → North America, Asia → North America,
  Oceania → anywhere) are rejected up front with a continent check
  (`RoutingService.land_connection_error`). Returns **422**:
  `"No road route exists between Europe and North America: trucks cannot travel
  between these locations by road (they are separated by ocean)."`
- **North America ↔ South America** is rejected with a specific reason — the
  Pan-American Highway is physically interrupted by the **Darién Gap** — also
  **422**, in both directions.
- **Points off the road network** (e.g. an island such as Los Angeles → Honolulu,
  or any OSRM `NoRoute` / HTTP 400 response) surface OSRM's actual message via
  `RoutingServiceError` → **422** instead of a silent 500.
- **Connected landmasses** (Europe/Asia/Africa = Afro-Eurasia, and any
  intra-continent trip) are *not* pre-rejected — OSRM decides whether a road
  route actually exists.

### Geocoding

- An endpoint that cannot be geocoded returns **400** with
  `"Could not geocode start/finish location: <input>"`.
- Low-confidence results trigger a lenient fallback (state centroid); a
  `warnings[]` entry notes that approximate coordinates were used.
- The location-autocomplete endpoint ignores queries shorter than 3 chars and
  filters coarse matches; if the geocoder is unreachable it returns **503**.

### Fuel & trip feasibility

- **Empty tank** (`initial_fuel: "empty"`) is *not* a hard error: the route is
  still drawn and returned, with warnings such as
  `"Starting with empty tank - must refuel at start location..."`.
- Trip feasibility is validated leg by leg and surfaced as warnings, never a
  crash: first stop beyond initial range, any inter-stop leg or the final leg
  exceeding the vehicle range, and "trip distance exceeds initial range".

### Detour & re-route safety

- After re-routing *through* the chosen stops, if any driven leg exceeds the
  vehicle range (+1 mi guard) the app **falls back to the original projected
  route** instead of returning an infeasible detour.
- Degenerate geometry (zero-length route line) is guarded in projection code.
- Stations projecting onto the very endpoints (mile 0 / destination) are
  excluded from suggestions since they add no value.

### Caching

- 10-minute response cache whose key includes the **station dataset version**
  (count + max `opis_id`), so a dataset reload naturally invalidates stale
  responses.
- 24-hour OSRM route cache; Redis is used when reachable, else a process-local
  LocMem cache keeps the app fully self-contained.

  I did this one especially to make sure of the requirement that the APIs should be fast in response and this ensures exactly same as we need not recompute again for the same route we already did.     
---

## Management Commands

| Command                                  | Purpose                                        |
|------------------------------------------|------------------------------------------------|
| `python manage.py import_fuel_stations fuel_prices.csv` | Load stations from CSV (batched, idempotent) |
| `python manage.py backfill_locations`    | Fill `location` from `latitude`/`longitude`    |
| `python manage.py geocode_stations` / `geocode_all_stations` / `regeocode_stations` | Geocode stations for map display |

---
