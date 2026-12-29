"""Geocoding (Nominatim), routing (OSRM, exactly one call) and planning."""
import re
from functools import lru_cache

import requests

from .data import load_stations
from .fuel import InfeasibleRoute, plan_purchases
from .geo import cheapest_per_bucket, project_stations, sample_route

MPG = 10.0
TANK_GALLONS = 50.0
RANGE_MILES = MPG * TANK_GALLONS  # 500 miles
CORRIDOR_MILES = 15.0
ORIGIN_SEARCH_MILES = 25.0
METERS_PER_MILE = 1609.344

USER_AGENT = "spotter-backend-assessment/1.0 (Django fuel-route API)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving/{coords}"

_COORD_RE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$"
)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def parse_coordinates(text):
    """Return (lat, lon) if ``text`` is a "lat,lon" pair, else None."""
    match = _COORD_RE.match(text or "")
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ApiError(400, f"Coordinates out of range: {text!r}")
    return lat, lon


@lru_cache(maxsize=512)
def _geocode_cached(query):
    try:
        response = requests.get(
            NOMINATIM_URL,
            params={
                "q": query,
                "format": "jsonv2",
                "limit": 1,
                "countrycodes": "us",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(3, 10),
        )
        response.raise_for_status()
        results = response.json()
    except requests.RequestException as exc:
        raise ApiError(502, f"Geocoding service unavailable: {exc}") from exc
    if not results:
        raise ApiError(400, f"Could not find a US location for {query!r}.")
    return float(results[0]["lat"]), float(results[0]["lon"])


def resolve_place(text):
    """Accept "City,ST" / free text (geocoded, cached) or "lat,lon"."""
    coords = parse_coordinates(text)
    if coords is not None:
        return coords
    return _geocode_cached(" ".join(text.strip().lower().split()))


@lru_cache(maxsize=256)
def _fetch_route_cached(start_lat, start_lon, finish_lat, finish_lon):
    coords = f"{start_lon},{start_lat};{finish_lon},{finish_lat}"
    try:
        response = requests.get(
            OSRM_URL.format(coords=coords),
            params={
                "overview": "full",
                "geometries": "geojson",
                "annotations": "distance,duration",
                "steps": "false",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(3, 15),
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise ApiError(502, f"Routing service unavailable: {exc}") from exc
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise ApiError(422, "No driving route found between start and finish.")
    return payload["routes"][0]


def plan_route(start_text, finish_text):
    """Build the full API response for one start/finish pair.

    Makes at most two geocoding calls (zero when coordinates are given,
    cached afterwards) and exactly one OSRM routing call.
    """
    start_lat, start_lon = resolve_place(start_text)
    finish_lat, finish_lon = resolve_place(finish_text)

    route = _fetch_route_cached(
        round(start_lat, 5), round(start_lon, 5),
        round(finish_lat, 5), round(finish_lon, 5),
    )
    distance_miles = route["distance"] / METERS_PER_MILE
    duration_seconds = route["duration"]
    geometry = route["geometry"]

    samples = sample_route(geometry["coordinates"], total_miles=distance_miles)
    corridor = project_stations(load_stations(), samples, CORRIDOR_MILES)

    assumptions = [
        "Vehicle range 500 miles (50 gallon tank at 10 mpg), starting with an empty tank.",
        "Station coordinates are city-level (derived from GeoNames cities500); "
        "the CSV contains no coordinates, so a station's mile marker is where "
        "its city projects onto the route.",
        f"Only stations whose city lies within {CORRIDOR_MILES:.0f} miles of the "
        "route are considered; detour driving to a station is not charged.",
        "Fuel use is based on route distance only; the plan arrives at the "
        "destination with an (approximately) empty tank.",
    ]

    # Virtual origin purchase: the cheapest station near the start is treated
    # as the initial fill at mile 0, since the tank starts empty and the
    # vehicle cannot drive to a first station on no fuel.
    origin_candidates = [s for s in corridor if s.mile <= ORIGIN_SEARCH_MILES]
    search_miles = ORIGIN_SEARCH_MILES
    if not origin_candidates:
        search_miles = 50.0
        origin_candidates = [s for s in corridor if s.mile <= search_miles]
    if origin_candidates:
        origin_station = min(origin_candidates, key=lambda s: s.price)
        assumptions.append(
            f"Initial fill is priced at the cheapest station within "
            f"{search_miles:.0f} miles of the origin "
            f"({origin_station.name}, {origin_station.city}, "
            f"{origin_station.state}) and treated as a purchase at mile 0."
        )
    elif corridor:
        # The price dataset has no station near some origins (for example
        # only 16 California rows, none near Los Angeles). Rather than fail,
        # price the initial fill at the first station on the route and say so.
        origin_station = corridor[0]
        assumptions.append(
            f"No station in the dataset lies within 50 miles of the origin, "
            f"so the initial fill is priced at the first station on the route "
            f"({origin_station.name}, {origin_station.city}, "
            f"{origin_station.state}, mile {origin_station.mile:.0f}) and "
            f"treated as a purchase at mile 0."
        )
    else:
        raise ApiError(
            422,
            "No fuel stations found along this route in the price dataset.",
        )

    candidates = [
        s for s in corridor
        if s is not origin_station and 0 < s.mile < distance_miles - 0.01
        and not (
            s.station_id == origin_station.station_id
            and s.name == origin_station.name
            and s.address == origin_station.address
        )
    ]
    stations = [origin_station.at_mile(0.0)] + cheapest_per_bucket(candidates)

    try:
        purchases, total_gallons, total_cost = plan_purchases(
            stations, distance_miles, mpg=MPG, tank_gallons=TANK_GALLONS
        )
    except InfeasibleRoute as exc:
        raise ApiError(422, str(exc)) from exc

    fuel_stops = [
        {
            "name": p.station.name,
            "city": p.station.city,
            "state": p.station.state,
            "address": p.station.address,
            "price_per_gallon": round(p.station.price, 4),
            "mile": round(p.station.mile, 1),
            "gallons": round(p.gallons, 2),
            "cost": round(p.cost, 2),
            "lat": p.station.lat,
            "lon": p.station.lon,
        }
        for p in purchases
    ]

    return {
        "start": {"input": start_text, "lat": start_lat, "lon": start_lon},
        "finish": {"input": finish_text, "lat": finish_lat, "lon": finish_lon},
        "distance_miles": round(distance_miles, 1),
        "duration_seconds": round(duration_seconds),
        "duration_hours": round(duration_seconds / 3600, 2),
        "vehicle": {
            "mpg": MPG,
            "tank_gallons": TANK_GALLONS,
            "range_miles": RANGE_MILES,
        },
        "route": geometry,  # GeoJSON LineString, [lon, lat] pairs
        "map_url": (
            "https://www.openstreetmap.org/directions"
            f"?engine=fossgis_osrm_car&route={start_lat},{start_lon}"
            f";{finish_lat},{finish_lon}"
        ),
        "fuel_stops": fuel_stops,
        "total_fuel_gallons": round(total_gallons, 2),
        "total_cost": round(total_cost, 2),
        "stations_considered": len(stations),
        "assumptions": assumptions,
    }
