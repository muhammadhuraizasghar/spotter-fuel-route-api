"""Load the fuel-price CSV once and join it to derived city coordinates.

The supplied CSV has no coordinates. ``data/city_coords.json`` maps
"city|ST" (lowercase city) to [lat, lon] derived from the GeoNames
cities500 dataset (CC BY 4.0, https://www.geonames.org/). It covers about
87% of CSV rows; stations whose city could not be matched are skipped.
Coordinates are therefore city-level, not exact truck-stop locations.
"""
import csv
import gzip
import json
from functools import lru_cache
from pathlib import Path

from .fuel import Station

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
FUEL_CSV = DATA_DIR / "fuel-prices-for-be-assessment.csv"
CITY_COORDS = DATA_DIR / "city_coords.json"


@lru_cache(maxsize=1)
def load_stations():
    with open(CITY_COORDS, encoding="utf-8") as fh:
        city_coords = json.load(fh)

    stations = {}
    # Prefer the plain CSV; fall back to the gzipped copy shipped for
    # size-constrained serverless deploys.
    gz = FUEL_CSV.with_suffix(".csv.gz")
    opener = gzip.open if not FUEL_CSV.exists() and gz.exists() else open
    path = FUEL_CSV if FUEL_CSV.exists() else gz
    with opener(path, "rt", newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            city = (row.get("City") or "").strip()
            state = (row.get("State") or "").strip().upper()
            coords = city_coords.get(f"{city.lower()}|{state}")
            if coords is None:
                continue
            try:
                price = float(row["Retail Price"])
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            station = Station(
                name=(row.get("Truckstop Name") or "").strip(),
                city=city,
                state=state,
                address=(row.get("Address") or "").strip(),
                price=price,
                lat=float(coords[0]),
                lon=float(coords[1]),
                station_id=(row.get("OPIS Truckstop ID") or "").strip(),
            )
            # The CSV contains duplicate rows for the same stop; keep the
            # cheapest row per (name, address, city, state).
            key = (station.name.lower(), station.address.lower(), city.lower(), state)
            if key not in stations or price < stations[key].price:
                stations[key] = station
    return tuple(stations.values())
