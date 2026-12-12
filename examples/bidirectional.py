"""A two-hour visit with rooftop generation, charging and grid export."""

from chargegrid import simulate_charging_sessions
from chargegrid.charging_models import (
    ChargerSpec,
    ChargingPort,
    ChargingScenario,
    ChargingSession,
    ConnectorSpec,
    PowerSchedule,
    SiteProfile,
    TimeGrid,
    VehicleInterface,
    VehicleSpec,
)


def run(allow_export=True):
    inlet = VehicleInterface("dc", 20, max_discharge_kw=10)
    car = VehicleSpec("ev", 60, 20, (inlet,), max_battery_discharge_kw=10)
    charger = ChargerSpec(
        "unit",
        "dc",
        ("dc",),
        20,
        20,
        max_grid_export_kw=10,
        max_connector_discharge_kw=10,
        charge_efficiency=0.9,
        discharge_efficiency=0.9,
    )
    site = SiteProfile(
        "yard",
        (8, 8),
        export_limit_kw=(4, 4),
        base_load_kw=(2, 2),
        pv_available_kw=(4, 0),
        import_price_per_kwh=(0.2, 0.3),
        export_price_per_kwh=(0.1, 0.1),
        import_carbon_kg_per_kwh=(0.4, 0.4),
    )
    visit = ChargingSession(
        "s",
        "car",
        "ev",
        "p",
        "dc",
        0,
        2,
        0.5,
        0.5,
        allow_v2g=allow_export,
        reserve_soc=0.4,
    )
    case = ChargingScenario(
        TimeGrid((0, 1, 2)),
        (ConnectorSpec("dc", "dc"),),
        (car,),
        (charger,),
        (ChargingPort("p", "unit", "yard"),),
        (site,),
        (visit,),
    )
    return simulate_charging_sessions(case, PowerSchedule(("s",), ((12, -9),)))


if __name__ == "__main__":
    result = run()
    print("EV power (kW)", result.session_grid_power_kw)
    print("Site power (kW)", result.net_grid_kw)
    print("Battery (kWh)", result.battery_energy_kwh)
    print("Cost", result.energy_cost_by_site)
    print("Imported emissions (kg)", result.import_emissions_kg_by_site)
    print("Request error (kWh)", result.request_tracking_error_kwh)
