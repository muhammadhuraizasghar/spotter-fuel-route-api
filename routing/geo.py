"""Route geometry helpers: sampling, grid index and station projection."""
import math
from collections import defaultdict

EARTH_RADIUS_MILES = 3958.8


def haversine_miles(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def sample_route(coordinates, total_miles=None, step_miles=1.0):
    """Sample a GeoJSON LineString ([lon, lat] pairs) every ``step_miles``.

    Returns a list of (lat, lon, mile_marker). Mile markers are scaled so the
    final point sits exactly at ``total_miles`` (the routing engine's
    reported distance) when given.
    """
    if len(coordinates) < 2:
        raise ValueError("Route geometry needs at least two points.")
    segments = []  # (lat1, lon1, lat2, lon2, length_miles, start_mile)
    cumulative = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(coordinates, coordinates[1:]):
        length = haversine_miles(lat1, lon1, lat2, lon2)
        segments.append((lat1, lon1, lat2, lon2, length, cumulative))
        cumulative += length
    if cumulative <= 0:
        raise ValueError("Route geometry has zero length.")
    scale = (total_miles / cumulative) if total_miles else 1.0

    samples = []
    target = 0.0
    seg_idx = 0
    while target < cumulative:
        while seg_idx < len(segments) - 1 and (
            segments[seg_idx][5] + segments[seg_idx][4] < target
        ):
            seg_idx += 1
        lat1, lon1, lat2, lon2, length, start = segments[seg_idx]
        frac = 0.0 if length == 0 else min(1.0, (target - start) / length)
        samples.append(
            (lat1 + (lat2 - lat1) * frac, lon1 + (lon2 - lon1) * frac, target * scale)
        )
        target += step_miles
    lon_last, lat_last = coordinates[-1]
    samples.append((lat_last, lon_last, cumulative * scale))
    return samples


def project_stations(stations, samples, corridor_miles=15.0):
    """Attach a mile marker to every station within ``corridor_miles``.

    A lat/lon grid index over the sampled route points keeps this fast:
    each station only measures distance to samples in nearby grid cells.
    The station's mile marker is the mile marker of its nearest sample.
    """
    cell = 0.3  # degrees, ~20 miles of latitude
    grid = defaultdict(list)
    for lat, lon, mile in samples:
        grid[(math.floor(lat / cell), math.floor(lon / cell))].append((lat, lon, mile))

    projected = []
    for station in stations:
        ci, cj = math.floor(station.lat / cell), math.floor(station.lon / cell)
        best_dist, best_mile = None, None
        # +/-1 latitude cell and +/-2 longitude cells always cover a
        # 15-mile corridor at US latitudes.
        for di in (-1, 0, 1):
            for dj in (-2, -1, 0, 1, 2):
                for lat, lon, mile in grid.get((ci + di, cj + dj), ()):
                    dist = haversine_miles(station.lat, station.lon, lat, lon)
                    if best_dist is None or dist < best_dist:
                        best_dist, best_mile = dist, mile
        if best_dist is not None and best_dist <= corridor_miles:
            projected.append(station.at_mile(best_mile, detour_miles=best_dist))
    projected.sort(key=lambda s: s.mile)
    return projected


def cheapest_per_bucket(stations, bucket_miles=5.0):
    """Keep only the cheapest station in each small mile bucket.

    Stations sharing a city share coordinates, so without this the planner
    would consider hundreds of near-identical stops. Ties go to the station
    closest to the route.
    """
    best = {}
    for station in stations:
        bucket = int(station.mile // bucket_miles)
        current = best.get(bucket)
        if current is None or (station.price, station.detour_miles) < (
            current.price,
            current.detour_miles,
        ):
            best[bucket] = station
    return [best[b] for b in sorted(best)]
