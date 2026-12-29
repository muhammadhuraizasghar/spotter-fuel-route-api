# Fuel Route Planner API (Spotter Backend Assessment)

A Django API that takes a start and finish location within the USA and
returns the driving route as map data plus the cheapest possible fuel stops
along it, and the total money spent on fuel.

Vehicle assumptions from the brief: **500-mile range, 10 mpg** — modelled as
a 50-gallon tank, starting empty.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

Then open <http://127.0.0.1:8000/> for a Leaflet map page (route line +
fuel-stop markers + cost table), or call the API directly:

```bash
curl "http://127.0.0.1:8000/api/route/?start=Chicago,IL&finish=Dallas,TX"
curl "http://127.0.0.1:8000/health/"
```

`start` and `finish` accept a place name (`Chicago,IL`, `Dallas, TX`, …) or
raw coordinates (`41.8781,-87.6298`). Coordinates skip geocoding entirely.

Run the tests (no network needed; geocoding and routing are mocked):

```bash
python manage.py test
python manage.py check
```

## API

### `GET /api/route/?start=Chicago,IL&finish=Dallas,TX`

Example response (geometry coordinates trimmed):

```json
{
  "start":  {"input": "Chicago,IL", "lat": 41.8755616, "lon": -87.6244212},
  "finish": {"input": "Dallas,TX",  "lat": 32.7762719, "lon": -96.7968559},
  "distance_miles": 967.2,
  "duration_seconds": 61805,
  "duration_hours": 17.17,
  "vehicle": {"mpg": 10.0, "tank_gallons": 50.0, "range_miles": 500.0},
  "route": {"type": "LineString", "coordinates": [[-87.6244212, 41.8755616], "..."]},
  "map_url": "https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route=41.8755616,-87.6244212;32.7762719,-96.7968559",
  "fuel_stops": [
    {"name": "QUIKTRIP #7208", "city": "Bellwood", "state": "IL",
     "address": "I-290 EXIT 18A", "price_per_gallon": 3.079, "mile": 0.0,
     "gallons": 8.6, "cost": 26.48, "lat": 41.88142, "lon": -87.88312},
    {"name": "HUCKS FOOD & FUEL #379", "city": "Marion", "state": "IL",
     "address": "I-57, EXIT 53", "price_per_gallon": 2.929, "mile": 317.0,
     "gallons": 47.4, "cost": 138.83, "lat": 37.73061, "lon": -88.93313}
  ],
  "total_fuel_gallons": 96.72,
  "total_cost": 284.81,
  "stations_considered": 66,
  "assumptions": ["..."]
}
```

(That is a real run: Chicago → Dallas, 967.2 miles, 8 fuel stops,
96.72 gallons, **$284.81** total.)

Errors return JSON with a suitable status: `400` for missing parameters or
an unfindable place, `422` for no route or a fuel gap longer than the
500-mile range, `502` if an upstream service is unavailable.

### `GET /health/` (also `/api/health/`)

Returns `{"status": "ok"}`.

### `GET /`

A small Leaflet/OpenStreetMap page that calls the API and draws the route
and fuel stops, with a cost table. Defaults to Chicago → Dallas.

## How it works

1. **Geocode** each place name with Nominatim (OpenStreetMap), restricted to
   the US and cached in-process. Raw `lat,lon` inputs skip this step.
2. **Route with exactly one OSRM call** (`router.project-osrm.org`, free, no
   API key) requesting full GeoJSON geometry plus distance/duration
   annotations. Results are cached per coordinate pair.
3. **Project stations onto the route.** The supplied fuel-price CSV
   (`data/fuel-prices-for-be-assessment.csv`, 8,151 rows) has no
   coordinates, so each station is located by its city using
   `data/city_coords.json` — city coordinates derived from the
   [GeoNames](https://www.geonames.org/) cities500 dataset (CC BY 4.0),
   covering ~87% of CSV rows. The route polyline is sampled every mile and
   indexed in a lat/lon grid; a station is a candidate if its city lies
   within a 15-mile corridor of the route, and its mile marker is where the
   city projects onto the route. Only the cheapest station per 5-mile
   bucket is kept, since stations in one city share coordinates.
4. **Optimise fuel purchases exactly.** This is the classic gas-station
   problem, solved with the optimal lookahead strategy rather than a
   discretised DP: at each station, look ahead within one tank's range for
   the first cheaper station (the destination counts as price 0, so the
   vehicle never arrives carrying paid-for fuel it did not need). Buy only
   enough to reach that cheaper station; if none is reachable, fill the
   tank. This is provably minimum-cost for continuous gallons — any gallon
   bought beyond reaching a cheaper station could be bought there instead,
   and if no cheaper station is reachable every gallon needed meanwhile
   must come from stations at least as expensive as the current one. The
   test suite verifies it against a brute-force 1-gallon DP on random
   cases. If any gap between candidate stations (or to the destination)
   exceeds 500 miles, the API returns `422` explaining the gap.

Response time: a first Chicago → Dallas request (2 geocodes + 1 routing
call + planning over ~6,300 loaded stations) takes a few seconds, dominated
by the upstream calls; a repeat request is served from cache in ~0.1s.

## Assumptions and limitations

- **Empty tank at the start.** The vehicle cannot drive to a first station
  on no fuel, so the initial fill is treated as a purchase at mile 0 priced
  at the cheapest station within 25 miles of the origin (widened to 50
  miles if needed). The dataset has no stations near some origins — only
  16 California rows, none near Los Angeles — so in that case the initial
  fill is priced at the first station on the route. Whichever rule was
  used is stated in the response's `assumptions` array.
- **City-level station coordinates.** Mile markers and corridor membership
  are based on the station's city, not the exact truck stop, because the
  CSV contains no coordinates. Stations whose city could not be matched in
  GeoNames (~13% of rows) are excluded.
- **No detour fuel.** Driving off-route to a station is not charged; fuel
  use is route distance ÷ 10 mpg, and the plan arrives at the destination
  with an approximately empty tank.
- Prices are taken as-is from the CSV (duplicated rows for the same stop
  are de-duplicated, keeping the cheapest).
- Geocoding/routing use the free public Nominatim and OSRM demo servers,
  which are rate-limited and not for heavy production traffic; a deployed
  version should self-host OSRM or use a commercial router. Only the
  endpoint URLs would change.

## Configuration and deployment

Settings are environment-driven: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`
(`1`/`true` to enable; off by default), `DJANGO_ALLOWED_HOSTS`
(comma-separated, default `*`). A `Procfile` and `render.yaml` are included
for a one-click Render/Heroku-style deploy with gunicorn + WhiteNoise:

```bash
gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
```

## Postman / Loom demo script

1. Start the server (`python manage.py runserver`) — or use the deployed URL.
2. In Postman, create a GET request to
   `{{base_url}}/api/route/?start=Chicago,IL&finish=Dallas,TX` and send it.
   Point out `distance_miles`, the GeoJSON `route`, `fuel_stops` (mile,
   price, gallons, cost per stop) and `total_cost`.
3. Open `{{base_url}}/` in the browser: the same route drawn on the map
   with a marker per fuel stop; click a marker to show its price and cost.
   Change the finish to another city (e.g. `Denver,CO` → `Salt Lake City,UT`)
   and re-plan live.
4. Back in Postman, show the coordinate form
   (`start=41.8781,-87.6298&finish=32.7767,-96.7970`) and an error case
   (omit `finish` → `400` with a JSON message).
5. Briefly explain the optimiser: one OSRM call, stations projected onto
   the route, cheapest-per-bucket, then the exact lookahead purchase plan —
   e.g. on Chicago → Dallas it fills 47.4 gallons at Marion, IL
   ($2.929/gal) to skip pricier stations until Texarkana, TX.

## Project layout

```
config/            Django project (settings, urls, wsgi/asgi)
routing/
  services.py      geocoding, one-call OSRM routing, response assembly
  fuel.py          exact minimum-cost purchase planner
  geo.py           route sampling, grid index, station projection
  data.py          CSV loading + city-coordinate join
  views.py, urls.py, templates/   API, health, Leaflet map page
  tests.py         optimiser, projection and mocked-API tests
data/              fuel-price CSV + derived city coordinates
```
