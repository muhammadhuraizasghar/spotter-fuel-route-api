"""Minimum-cost fuel purchase planning.

Exact method (no discretisation): this is the classic gas-station problem.
At each station, look ahead within one tank's range for the first cheaper
station (the destination counts as price 0, so we never arrive with paid-for
fuel we did not need). Buy only enough to reach that cheaper station; if
there is none within range, fill the tank. This greedy lookahead is provably
optimal for continuous gallons: any optimal plan can be transformed to buy
no more than this at the current station without increasing cost, because
every gallon bought here beyond reaching a cheaper station could instead be
bought there for less, and if no cheaper station is reachable, every gallon
needed before the next cheaper station must be bought at stations at least
as expensive as this one.
"""
from dataclasses import dataclass, replace


class InfeasibleRoute(Exception):
    """Raised when no sequence of stations keeps the vehicle in range."""


@dataclass(frozen=True)
class Station:
    name: str
    city: str
    state: str
    address: str
    price: float  # USD per gallon
    lat: float
    lon: float
    mile: float = 0.0  # mile marker along the route
    station_id: str = ""
    detour_miles: float = 0.0  # approx. distance from station city to route

    def at_mile(self, mile, detour_miles=None):
        return replace(
            self,
            mile=mile,
            detour_miles=self.detour_miles if detour_miles is None else detour_miles,
        )


@dataclass(frozen=True)
class Purchase:
    station: Station
    gallons: float

    @property
    def cost(self):
        return self.gallons * self.station.price


def plan_purchases(stations, distance_miles, mpg=10.0, tank_gallons=50.0):
    """Return (purchases, total_gallons, total_cost).

    ``stations`` must be sorted by mile and include the origin purchase
    station at mile 0. The vehicle starts with an empty tank.
    """
    if not stations or stations[0].mile > 1e-9:
        raise InfeasibleRoute("No fuel station available at the origin.")
    range_miles = mpg * tank_gallons

    # Feasibility: every leg between consecutive candidate stations (and the
    # final leg to the destination) must be within one tank's range.
    points = [s.mile for s in stations] + [distance_miles]
    for prev, nxt in zip(points, points[1:]):
        if nxt - prev > range_miles + 1e-9:
            raise InfeasibleRoute(
                f"No fuel station within range between mile {prev:.0f} and "
                f"mile {nxt:.0f} (gap {nxt - prev:.0f} mi > {range_miles:.0f} mi range)."
            )

    purchases = []
    fuel = 0.0  # gallons in tank on arrival at station i
    for i, station in enumerate(stations):
        # Find the first cheaper station reachable on one tank; the
        # destination acts as a price-0 station.
        target_mile = None
        for other in stations[i + 1:]:
            if other.mile - station.mile > range_miles + 1e-9:
                break
            if other.price < station.price - 1e-12:
                target_mile = other.mile
                break
        if target_mile is None and distance_miles - station.mile <= range_miles + 1e-9:
            target_mile = distance_miles

        if target_mile is not None:
            needed = (target_mile - station.mile) / mpg
        else:
            needed = tank_gallons
        buy = max(0.0, min(tank_gallons, needed) - fuel)
        if buy > 1e-9:
            purchases.append(Purchase(station=station, gallons=buy))
            fuel += buy
        assert fuel <= tank_gallons + 1e-6, "tank capacity exceeded"

        # Drive to the next station (or the destination).
        next_mile = stations[i + 1].mile if i + 1 < len(stations) else distance_miles
        fuel -= (next_mile - station.mile) / mpg
        assert fuel >= -1e-6, "vehicle ran out of fuel"
        fuel = max(0.0, fuel)

    total_gallons = sum(p.gallons for p in purchases)
    total_cost = sum(p.cost for p in purchases)
    return purchases, total_gallons, total_cost
