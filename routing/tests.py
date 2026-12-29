import random
from unittest.mock import patch

from django.test import SimpleTestCase

from . import services
from .data import load_stations
from .fuel import InfeasibleRoute, Station, plan_purchases
from .geo import cheapest_per_bucket, project_stations, sample_route


def station(mile, price, name=None, lat=40.0, lon=-90.0):
    return Station(
        name=name or f"S{mile}",
        city="Testville",
        state="IL",
        address="I-55 EXIT 1",
        price=price,
        lat=lat,
        lon=lon,
        mile=mile,
    )


class OptimizerTests(SimpleTestCase):
    def test_cheaper_ahead_means_buy_minimum_now(self):
        # Prices fall along the route: only ever buy enough to reach the
        # next, cheaper station. 900 miles at 10 mpg = 90 gallons total.
        stations = [station(0, 4.0), station(300, 3.0), station(600, 2.0)]
        purchases, gallons, cost = plan_purchases(stations, 900)
        self.assertEqual([p.gallons for p in purchases], [30.0, 30.0, 30.0])
        self.assertAlmostEqual(gallons, 90.0)
        self.assertAlmostEqual(cost, 30 * 4 + 30 * 3 + 30 * 2)

    def test_cheap_first_station_fill_and_skip_expensive(self):
        # Fill the 50-gallon tank at the cheap origin, skip the expensive
        # station at mile 300 entirely, top up at mile 500.
        stations = [station(0, 2.0), station(300, 5.0), station(500, 3.0)]
        purchases, gallons, cost = plan_purchases(stations, 800)
        self.assertEqual(
            [(p.station.mile, p.gallons) for p in purchases],
            [(0, 50.0), (500, 30.0)],
        )
        self.assertAlmostEqual(cost, 50 * 2 + 30 * 3)

    def test_never_buys_more_than_needed_to_finish(self):
        stations = [station(0, 3.0)]
        purchases, gallons, cost = plan_purchases(stations, 120)
        self.assertEqual(purchases[0].gallons, 12.0)
        self.assertAlmostEqual(cost, 36.0)

    def test_gap_beyond_range_is_infeasible(self):
        stations = [station(0, 3.0), station(600, 3.0)]
        with self.assertRaises(InfeasibleRoute):
            plan_purchases(stations, 900)

    def test_destination_beyond_range_is_infeasible(self):
        with self.assertRaises(InfeasibleRoute):
            plan_purchases([station(0, 3.0)], 501)

    def test_exactly_at_range_is_feasible(self):
        purchases, gallons, _ = plan_purchases(
            [station(0, 3.0), station(500, 3.0)], 1000
        )
        self.assertAlmostEqual(gallons, 100.0)

    def test_matches_brute_force_discretised_dp(self):
        # Random small cases: the exact planner must cost no more than an
        # independent brute-force DP over 1-gallon states, and must respect
        # tank capacity and never run dry (asserted inside plan_purchases).
        rng = random.Random(42)
        for _ in range(60):
            miles = [0]
            while miles[-1] < 700:
                miles.append(miles[-1] + rng.choice([100, 150, 200, 250]))
            distance = miles[-1] + rng.choice([100, 200])
            stations = [station(m, round(rng.uniform(2.5, 4.5), 2)) for m in miles]
            _, _, cost = plan_purchases(stations, distance)

            # Brute force: state = (station index, whole gallons on arrival).
            inf = float("inf")
            dp = {0: 0.0}
            points = [(s.mile, s.price) for s in stations] + [(distance, 0.0)]
            for i, (mile, price) in enumerate(points[:-1]):
                leg_gallons = int(round((points[i + 1][0] - mile) / 10))
                nxt = {}
                for arrival, spent in dp.items():
                    for buy in range(0, 51 - arrival):
                        if arrival + buy < leg_gallons:
                            continue
                        key = arrival + buy - leg_gallons
                        nxt[key] = min(nxt.get(key, inf), spent + buy * price)
                dp = nxt
            brute = min(dp.values())
            self.assertLessEqual(cost, brute + 1e-6)


class ProjectionTests(SimpleTestCase):
    def test_station_near_route_projected_far_station_excluded(self):
        # Straight east-west route along latitude 40.
        samples = sample_route([[-91.0, 40.0], [-89.0, 40.0]], total_miles=106)
        near = station(0, 3.0, name="near", lat=40.05, lon=-90.0)
        far = station(0, 2.0, name="far", lat=41.5, lon=-90.0)
        projected = project_stations([near, far], samples, corridor_miles=15)
        self.assertEqual([s.name for s in projected], ["near"])
        self.assertAlmostEqual(projected[0].mile, 53, delta=3)

    def test_cheapest_per_bucket(self):
        stations = [station(1, 3.5), station(3, 3.1), station(7, 3.9)]
        kept = cheapest_per_bucket(stations, bucket_miles=5)
        self.assertEqual([(s.mile, s.price) for s in kept], [(3, 3.1), (7, 3.9)])


class DataTests(SimpleTestCase):
    def test_csv_loaded_with_city_coordinates(self):
        stations = load_stations()
        self.assertGreater(len(stations), 5000)
        self.assertTrue(all(s.price > 0 for s in stations))


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def fake_get_factory(calls):
    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if "nominatim" in url:
            q = params["q"]
            if "chicago" in q:
                return FakeResponse([{"lat": "41.8781", "lon": "-87.6298"}])
            return FakeResponse([{"lat": "32.7767", "lon": "-96.7970"}])
        return FakeResponse(
            {
                "code": "Ok",
                "routes": [
                    {
                        "distance": 900 * 1609.344,
                        "duration": 13 * 3600,
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [
                                [-87.6298, 41.8781],
                                [-90.0, 38.6],
                                [-92.3, 34.7],
                                [-96.7970, 32.7767],
                            ],
                        },
                    }
                ],
            }
        )

    return fake_get


SYNTHETIC_STATIONS = (
    station(0, 3.60, name="Origin Cheap", lat=41.90, lon=-87.65),
    station(0, 3.10, name="St Louis", lat=38.63, lon=-90.20),
    station(0, 3.40, name="Little Rock", lat=34.75, lon=-92.29),
    station(0, 9.99, name="Far Away", lat=47.6, lon=-122.3),
)


class ApiTests(SimpleTestCase):
    def setUp(self):
        services._geocode_cached.cache_clear()
        services._fetch_route_cached.cache_clear()

    def test_health_and_index(self):
        self.assertEqual(self.client.get("/health/").json(), {"status": "ok"})
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "leaflet")

    def test_missing_parameters(self):
        response = self.client.get("/api/route/", {"start": "Chicago,IL"})
        self.assertEqual(response.status_code, 400)

    def test_route_api_one_routing_call_and_response_shape(self):
        calls = []
        with patch.object(services.requests, "get", side_effect=fake_get_factory(calls)), \
             patch.object(services, "load_stations", return_value=SYNTHETIC_STATIONS):
            response = self.client.get(
                "/api/route/", {"start": "Chicago,IL", "finish": "Dallas,TX"}
            )
            # Repeat request is served from cache: no new upstream calls.
            self.client.get(
                "/api/route/", {"start": "Chicago,IL", "finish": "Dallas,TX"}
            )
        self.assertEqual(response.status_code, 200)
        osrm_calls = [c for c in calls if "router.project-osrm.org" in c]
        nominatim_calls = [c for c in calls if "nominatim" in c]
        self.assertEqual(len(osrm_calls), 1)
        self.assertEqual(len(nominatim_calls), 2)

        data = response.json()
        self.assertEqual(data["distance_miles"], 900.0)
        self.assertEqual(data["route"]["type"], "LineString")
        self.assertIn("openstreetmap.org/directions", data["map_url"])
        self.assertAlmostEqual(data["total_fuel_gallons"], 90.0, delta=0.01)
        self.assertGreater(data["total_cost"], 0)
        self.assertTrue(data["fuel_stops"])
        for stop in data["fuel_stops"]:
            for field in ("name", "city", "state", "address",
                          "price_per_gallon", "mile", "gallons", "cost"):
                self.assertIn(field, stop)
        self.assertTrue(data["assumptions"])

    def test_origin_without_nearby_station_falls_back_to_first_on_route(self):
        # Dataset has no stations near some origins (e.g. Los Angeles):
        # price the initial fill at the first station on the route instead
        # of failing, and disclose it in the assumptions.
        calls = []
        stations = (
            station(0, 3.50, name="Downstate", lat=40.0, lon=-89.0),
            SYNTHETIC_STATIONS[1],  # St Louis
            SYNTHETIC_STATIONS[2],  # Little Rock
        )
        with patch.object(services.requests, "get", side_effect=fake_get_factory(calls)), \
             patch.object(services, "load_stations", return_value=stations):
            response = self.client.get(
                "/api/route/", {"start": "Chicago,IL", "finish": "Dallas,TX"}
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            any("first station on the route" in a
                for a in response.json()["assumptions"])
        )

    def test_coordinate_inputs_skip_geocoding(self):
        calls = []
        with patch.object(services.requests, "get", side_effect=fake_get_factory(calls)), \
             patch.object(services, "load_stations", return_value=SYNTHETIC_STATIONS):
            response = self.client.get(
                "/api/route/",
                {"start": "41.8781,-87.6298", "finish": "32.7767,-96.7970"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([c for c in calls if "nominatim" in c], [])
        self.assertEqual(len([c for c in calls if "osrm" in c]), 1)
