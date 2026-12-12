"""One hour, one vehicle and a 12 kW site connection."""

from chargegrid import simulate_charging_sessions
from chargegrid.charging_models import (
    ChargerSpec,
    ChargingPort,
    ChargingScenario,
    ChargingSession,
    ConnectorSpec,
    SiteProfile,
    TimeGrid,
    VehicleInterface,
    VehicleSpec,
)


def run():
    case = ChargingScenario(
        time=TimeGrid((0, 1)),
        connectors=(ConnectorSpec("dc", "dc"),),
        vehicles=(VehicleSpec("ev", 60, 50, (VehicleInterface("dc", 50),)),),
        chargers=(ChargerSpec("fast", "dc", ("dc",), 50, 50, charge_efficiency=0.9),),
        ports=(ChargingPort("p1", "fast", "depot"),),
        sites=(SiteProfile("depot", (12,)),),
        sessions=(ChargingSession("visit", "car", "ev", "p1", "dc", 0, 1, 0.2, 0.8),),
    )
    return simulate_charging_sessions(case)


if __name__ == "__main__":
    result = run()
    print("Final energy (kWh)", result.battery_energy_kwh[0, -1])
    print("Session summary", result.outcomes[0])
