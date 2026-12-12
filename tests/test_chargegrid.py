from pathlib import Path
import math
import pytest
from chargegrid import (
    EmtEngineConfig,
    EmtModelSpec,
    TaperBatterySpec,
    advance_battery,
    probe_emt_engine,
    time_to_target,
)
from examples.session import run
from examples.transient import check, reference


def test_site_budget():
    result = run()
    assert result.grid_import_kw[0, 0] == pytest.approx(12)
    assert result.outcomes[0].departure_shortfall_kwh == pytest.approx(25.2)
    assert result.battery_energy_kwh[0, -1] == pytest.approx(22.8)
    assert result.conversion_losses_kw[0, 0] == pytest.approx(1.2)


@pytest.mark.parametrize("kw", [11, 22, 50, 100])
def test_time_inverse_and_balance(kw):
    pack = TaperBatterySpec(60, 50, charge_efficiency=0.9)
    args = dict(initial_energy_kwh=12, requested_grid_power_kw=kw)
    time = time_to_target(pack, target_energy_kwh=54, **args)
    result = advance_battery(pack, duration_hours=time, **args)
    assert result.final_energy_kwh == pytest.approx(54)
    assert result.grid_energy_kwh - result.conversion_loss_kwh == pytest.approx(42)
    assert math.isinf(time_to_target(pack, target_energy_kwh=60, **args))


def test_discharge():
    pack = TaperBatterySpec(
        60, 50, max_battery_discharge_kw=10, discharge_efficiency=0.9
    )
    result = advance_battery(
        pack, initial_energy_kwh=12, requested_grid_power_kw=-9, duration_hours=1
    )
    assert result.final_energy_kwh == pytest.approx(2)
    assert result.grid_energy_kwh == pytest.approx(-9)


def test_native_boundary(tmp_path):
    with pytest.raises(ValueError):
        EmtModelSpec("bad", str(tmp_path), "../example", "ngspice_circuit", ())
    probe = probe_emt_engine(EmtEngineConfig(executable=str(tmp_path / "missing")))
    assert probe.availability == "unavailable"
    assert reference(0) == 0
    assert reference(1) == pytest.approx(12)


@pytest.mark.parametrize("engine", ["ngspice", "dpsim"])
def test_native(engine, tmp_path):
    if probe_emt_engine(EmtEngineConfig(engine)).availability == "unavailable":
        pytest.skip(f"{engine} unavailable")
    for us in (100, 50, 25):
        assert check(engine, us / 1e6, Path(tmp_path) / str(us)) < 0.01


def test_bidirectional_meter_balance():
    from examples.bidirectional import run as visit

    result = visit()
    assert result.session_grid_power_kw[0] == pytest.approx([10, -6])
    assert result.net_grid_kw[0] == pytest.approx([8, -4])
    assert result.battery_energy_kwh[0] == pytest.approx([30, 39, 39 - 6 / 0.9])
    assert result.energy_cost_by_site[0] == pytest.approx(1.2)
    assert result.import_emissions_kg_by_site[0] == pytest.approx(3.2)
    assert result.request_tracking_error_kwh == pytest.approx(5)
    assert result.feasible and not result.requested_schedule_feasible
    assert visit(False).session_grid_power_kw[0, 1] == 0
