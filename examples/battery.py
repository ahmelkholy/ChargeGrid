"""Compare constant grid requests for a 60 kWh pack."""

from chargegrid import TaperBatterySpec, time_to_target

pack = TaperBatterySpec(60, 50, charge_efficiency=0.9)
for power in (11, 22, 50, 100):
    hours = time_to_target(
        pack, initial_energy_kwh=12, target_energy_kwh=54, requested_grid_power_kw=power
    )
    print(f"{power} kW → {hours * 60:.2f} min")
