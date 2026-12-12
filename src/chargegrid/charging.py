"""Session-level G2V/V2G accounting with explicit equipment and site limits.

This is a constant-power, constant-efficiency planning model. It evaluates
provided schedules or a charge-to-departure-target baseline. It does not infer
queues/trips or claim AC voltage feasibility, charging taper or battery aging.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from .charging_models import (
    ChargerSpec,
    ChargingScenario,
    PowerSchedule,
    VehicleSpec,
    _number,
)
from .contracts import ConstraintViolation, _jsonable


@dataclass(frozen=True, slots=True)
class ChargingLimits:
    max_grid_charge_kw: float
    max_grid_discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float


def charging_limits(
    vehicle: VehicleSpec,
    charger: ChargerSpec,
    connector_id: str,
    *,
    allow_v2g: bool = False,
) -> ChargingLimits:
    """Intersect limits after converting them to the same grid-side boundary."""
    if type(allow_v2g) is not bool:
        raise ValueError("allow_v2g must be an explicit boolean")
    if connector_id not in charger.connector_ids:
        raise ValueError("Charger does not support the requested connector")
    inlet = vehicle.interface(connector_id)
    eta_c = charger.charge_efficiency * inlet.charge_efficiency
    eta_d = charger.discharge_efficiency * inlet.discharge_efficiency
    charge = min(
        charger.max_grid_import_kw,
        charger.max_connector_charge_kw / charger.charge_efficiency,
        inlet.max_charge_kw / charger.charge_efficiency,
        vehicle.max_battery_charge_kw / eta_c,
    )
    discharge = (
        min(
            charger.max_grid_export_kw,
            charger.max_connector_discharge_kw * charger.discharge_efficiency,
            inlet.max_discharge_kw * charger.discharge_efficiency,
            vehicle.max_battery_discharge_kw * eta_d,
        )
        if allow_v2g
        else 0.0
    )
    return ChargingLimits(float(charge), float(discharge), float(eta_c), float(eta_d))


@dataclass(frozen=True, slots=True)
class SessionOutcome:
    session_id: str
    initial_energy_kwh: float
    departure_energy_kwh: float
    required_departure_energy_kwh: float
    departure_shortfall_kwh: float
    battery_throughput_kwh: float
    throughput_cost: float


@dataclass(frozen=True, slots=True)
class ChargingResult:
    """Rows follow declared IDs; energy states have one extra boundary column.

    Grid/connector/battery power are signed, positive into the vehicle. Session
    energy is held at its initial/final value outside the connection window;
    the connected mask distinguishes those padded states from active sessions.
    Site import/export are nonnegative; net_grid_kw is signed into the site.
    """

    time_edges_hours: np.ndarray
    input_time_indices: np.ndarray
    session_ids: tuple[str, ...]
    site_ids: tuple[str, ...]
    connected: np.ndarray
    requested_grid_power_kw: np.ndarray
    session_grid_power_kw: np.ndarray
    connector_power_kw: np.ndarray
    battery_power_kw: np.ndarray
    battery_energy_kwh: np.ndarray
    conversion_losses_kw: np.ndarray
    site_ev_power_kw: np.ndarray
    base_load_kw: np.ndarray
    pv_available_kw: np.ndarray
    pv_used_kw: np.ndarray
    pv_curtailed_kw: np.ndarray
    grid_import_kw: np.ndarray
    grid_export_kw: np.ndarray
    energy_cost_by_site: np.ndarray
    import_emissions_kg_by_site: np.ndarray
    outcomes: tuple[SessionOutcome, ...]
    violations: tuple[ConstraintViolation, ...]
    control_mode: str

    @property
    def time_hours(self) -> np.ndarray:
        return self.time_edges_hours[:-1]

    @property
    def interval_hours(self) -> np.ndarray:
        durations: np.ndarray = np.diff(self.time_edges_hours)
        return durations

    @property
    def net_grid_kw(self) -> np.ndarray:
        net: np.ndarray = self.grid_import_kw - self.grid_export_kw
        return net

    @property
    def feasible(self) -> bool:
        return not self.violations

    @property
    def requests_followed(self) -> bool:
        return bool(
            np.allclose(
                self.requested_grid_power_kw,
                self.session_grid_power_kw,
                rtol=0,
                atol=1e-9,
            )
        )

    @property
    def requested_schedule_feasible(self) -> bool:
        """A feasible realized trace alone does not validate its unclipped requests."""
        return self.feasible and self.requests_followed

    @property
    def request_tracking_error_kwh(self) -> float:
        return float(
            np.sum(
                np.abs(self.requested_grid_power_kw - self.session_grid_power_kw)
                * self.interval_hours
            )
        )

    @property
    def total_cost(self) -> float:
        return float(
            np.sum(self.energy_cost_by_site)
            + sum(o.throughput_cost for o in self.outcomes)
        )

    def to_dict(self) -> dict:
        result: dict = _jsonable(asdict(self))
        result.update(
            {
                "net_grid_kw": self.net_grid_kw.tolist(),
                "feasible": self.feasible,
                "requests_followed": self.requests_followed,
                "requested_schedule_feasible": self.requested_schedule_feasible,
                "request_tracking_error_kwh": self.request_tracking_error_kwh,
                "total_cost": self.total_cost,
                "total_import_emissions_kg": float(
                    np.sum(self.import_emissions_kg_by_site)
                ),
                "model": "constant_power_session_dispatch_v1",
                "allocation_policy": "earliest_departure_then_session_id",
                "emissions_boundary": "site grid imports only; no export credit or embodied emissions",
                "site_limits_boundary": "net active power; AC network feasibility requires a separate evaluator",
            }
        )
        return result


@dataclass(frozen=True, slots=True)
class SitePowerAllocation:
    charge_kw: tuple[float, ...]
    discharge_kw: tuple[float, ...]
    pv_used_kw: float
    net_grid_kw: float


def allocate_site_power(
    charge_requests_kw: tuple[float, ...],
    discharge_requests_kw: tuple[float, ...],
    *,
    base_load_kw: float,
    pv_available_kw: float,
    import_limit_kw: float,
    export_limit_kw: float,
) -> SitePowerAllocation:
    """Allocate grid-side requests in supplied priority order, with PV priority.

    Requests must already respect equipment/battery limits. This shared power
    primitive has no interval averaging: the event-driven mobility engine uses
    it between completion events, and the session engine uses it for commands.
    Unavoidable base-load overloads remain in net_grid_kw for callers to report.
    """
    charge = [_number(v, "charge request", minimum=0) for v in charge_requests_kw]
    discharge = [
        _number(v, "discharge request", minimum=0) for v in discharge_requests_kw
    ]
    if len(charge) != len(discharge) or any(
        c > 0 and d > 0 for c, d in zip(charge, discharge)
    ):
        raise ValueError(
            "Site request pairs must have equal lengths and a single direction"
        )
    for name, value in (
        ("base load", base_load_kw),
        ("PV power", pv_available_kw),
        ("import limit", import_limit_kw),
        ("export limit", export_limit_kw),
    ):
        _number(value, name, minimum=0)

    def cap(values: list[float], budget: float) -> None:
        remaining = max(budget, 0.0)
        for i, value in enumerate(values):
            values[i] = min(value, remaining)
            remaining = max(remaining - values[i], 0.0)

    charging, exporting = sum(charge), sum(discharge)
    import_budget = import_limit_kw - base_load_kw + pv_available_kw + exporting
    if charging > import_budget:
        cap(charge, import_budget)
        charging = sum(charge)
    export_budget = export_limit_kw + base_load_kw + charging - pv_available_kw
    if exporting > export_budget:
        cap(discharge, export_budget)
        exporting = sum(discharge)
    pv_used = min(
        pv_available_kw, max(base_load_kw + charging - exporting + export_limit_kw, 0)
    )
    return SitePowerAllocation(
        tuple(charge),
        tuple(discharge),
        float(pv_used),
        float(base_load_kw + charging - exporting - pv_used),
    )


def simulate_charging_sessions(
    scenario: ChargingScenario,
    schedule: PowerSchedule | None = None,
) -> ChargingResult:
    """Evaluate full session windows and expose curtailed commands and shortfalls.

    Event refinement preserves partial-window energy and site peaks. Commands
    are saturated by equipment/SOC limits; site charge/export allocation uses
    earliest departure, then session ID. EV export is reduced before PV is
    curtailed. Exogenous base-load overloads remain explicit violations.
    """
    if not isinstance(scenario, ChargingScenario):
        raise ValueError("scenario must be a ChargingScenario")
    if schedule is not None and not isinstance(schedule, PowerSchedule):
        raise ValueError("schedule must be a PowerSchedule")
    sessions = scenario.sessions
    session_ids = tuple(s.session_id for s in sessions)
    schedule_rows = None
    if schedule is not None:
        if set(schedule.session_ids) != set(session_ids):
            raise ValueError("Schedule must contain exactly the scenario's session IDs")
        rows = dict(zip(schedule.session_ids, schedule.grid_power_kw))
        if any(len(row) != scenario.time.n_steps for row in rows.values()):
            raise ValueError("Schedule time dimension must match the input time grid")
        schedule_rows = np.asarray(
            [rows[sid] for sid in session_ids], dtype=float
        ).reshape(len(sessions), scenario.time.n_steps)

    edges = np.array(
        sorted(
            set(scenario.time.edges_hours)
            | {s.arrival_hour for s in sessions}
            | {s.departure_hour for s in sessions}
        ),
        dtype=float,
    )
    starts, durations = edges[:-1], np.diff(edges)
    source_indices = (
        np.searchsorted(scenario.time.edges_hours, starts, side="right") - 1
    )
    n_sessions, n_steps = len(sessions), len(starts)
    vehicles = {v.vehicle_type_id: v for v in scenario.vehicles}
    chargers = {c.charger_type_id: c for c in scenario.chargers}
    ports = {p.port_id: p for p in scenario.ports}
    site_ids = tuple(s.site_id for s in scenario.sites)
    site_index = {sid: i for i, sid in enumerate(site_ids)}
    assigned_sites = [site_index[ports[s.port_id].site_id] for s in sessions]
    vehicle_specs = [vehicles[s.vehicle_type_id] for s in sessions]
    charger_specs = [chargers[ports[s.port_id].charger_type_id] for s in sessions]
    limits = [
        charging_limits(v, c, s.connector_id, allow_v2g=s.allow_v2g)
        for s, v, c in zip(sessions, vehicle_specs, charger_specs)
    ]
    priority = sorted(
        range(n_sessions),
        key=lambda i: (sessions[i].departure_hour, sessions[i].session_id),
    )
    site_sessions = [
        [i for i in priority if assigned_sites[i] == j] for j in range(len(site_ids))
    ]

    def site_profile(name: str) -> np.ndarray:
        return np.asarray(
            [getattr(site, name) for site in scenario.sites], dtype=float
        )[:, source_indices]

    base, pv = site_profile("base_load_kw"), site_profile("pv_available_kw")
    import_limits, export_limits = (
        site_profile("import_limit_kw"),
        site_profile("export_limit_kw"),
    )
    derating = site_profile("charger_power_derating")
    pv_used = pv.copy()
    site_ev = np.zeros_like(base)
    energy = np.zeros((n_sessions, n_steps + 1))
    energy[:, 0] = [
        s.initial_soc * v.battery_capacity_kwh for s, v in zip(sessions, vehicle_specs)
    ]
    requested, grid, connector, battery = (
        np.zeros((n_sessions, n_steps)) for _ in range(4)
    )
    connected = np.zeros((n_sessions, n_steps), dtype=bool)
    violations = []
    for t, (start, dt) in enumerate(zip(starts, durations)):
        charge, discharge = np.zeros(n_sessions), np.zeros(n_sessions)
        for i, (session, vehicle, bound) in enumerate(
            zip(sessions, vehicle_specs, limits)
        ):
            active = session.arrival_hour <= start < session.departure_hour
            connected[i, t] = active
            command = (
                float(schedule_rows[i, source_indices[t]])
                if schedule_rows is not None
                else 0.0
            )
            if active:
                if schedule_rows is None:
                    required = (
                        session.required_departure_soc * vehicle.battery_capacity_kwh
                    )
                    command = min(
                        bound.max_grid_charge_kw,
                        max(required - energy[i, t], 0)
                        / (bound.charge_efficiency * dt),
                    )
                scale = derating[assigned_sites[i], t]
                headroom = max(
                    vehicle.max_soc * vehicle.battery_capacity_kwh - energy[i, t], 0
                )
                reserve = (
                    max(vehicle.min_soc, session.reserve_soc)
                    * vehicle.battery_capacity_kwh
                )
                available = max(energy[i, t] - reserve, 0)
                charge[i] = min(
                    max(command, 0),
                    bound.max_grid_charge_kw * scale,
                    headroom / (bound.charge_efficiency * dt),
                )
                discharge[i] = min(
                    max(-command, 0),
                    bound.max_grid_discharge_kw * scale,
                    available * bound.discharge_efficiency / dt,
                )
            requested[i, t] = command

        for j, indices in enumerate(site_sessions):
            allocation = allocate_site_power(
                tuple(charge[i] for i in indices),
                tuple(discharge[i] for i in indices),
                base_load_kw=base[j, t],
                pv_available_kw=pv[j, t],
                import_limit_kw=import_limits[j, t],
                export_limit_kw=export_limits[j, t],
            )
            charge[indices], discharge[indices] = (
                allocation.charge_kw,
                allocation.discharge_kw,
            )
            pv_used[j, t] = allocation.pv_used_kw
            site_ev[j, t] = sum(allocation.charge_kw) - sum(allocation.discharge_kw)
            net = allocation.net_grid_kw
            for name, excess, limit in (
                ("site_import_limit", net - import_limits[j, t], import_limits[j, t]),
                ("site_export_limit", -net - export_limits[j, t], export_limits[j, t]),
            ):
                if excess > 1e-9:
                    violations.append(
                        ConstraintViolation(
                            name, float(excess), float(limit), "kW", site_ids[j], t
                        )
                    )

        grid[:, t] = charge - discharge
        for i, (bound, charger) in enumerate(zip(limits, charger_specs)):
            connector[i, t] = (
                charge[i] * charger.charge_efficiency
                - discharge[i] / charger.discharge_efficiency
            )
            battery[i, t] = (
                charge[i] * bound.charge_efficiency
                - discharge[i] / bound.discharge_efficiency
            )
        energy[:, t + 1] = energy[:, t] + battery[:, t] * dt

    outcomes = []
    for i, (session, vehicle) in enumerate(zip(sessions, vehicle_specs)):
        required = session.required_departure_soc * vehicle.battery_capacity_kwh
        shortfall = max(required - energy[i, -1], 0.0)
        throughput = float(np.sum(np.abs(battery[i]) * durations))
        outcomes.append(
            SessionOutcome(
                session.session_id,
                float(energy[i, 0]),
                float(energy[i, -1]),
                float(required),
                float(shortfall),
                throughput,
                throughput * vehicle.throughput_cost_per_kwh,
            )
        )
        if shortfall > 1e-9:
            violations.append(
                ConstraintViolation(
                    "departure_energy",
                    float(shortfall),
                    float(required),
                    "kWh",
                    session.session_id,
                )
            )
    net_grid = base + site_ev - pv_used
    imports, exports = np.maximum(net_grid, 0), np.maximum(-net_grid, 0)
    costs = np.sum(
        (
            imports * site_profile("import_price_per_kwh")
            - exports * site_profile("export_price_per_kwh")
        )
        * durations,
        axis=1,
    )
    emissions = np.sum(
        imports * site_profile("import_carbon_kg_per_kwh") * durations, axis=1
    )
    losses = grid - battery
    if not all(
        np.all(np.isfinite(a))
        for a in (energy, grid, battery, losses, costs, emissions)
    ):
        raise ValueError(
            "Nonfinite dispatch result; check input magnitudes and efficiencies"
        )
    if np.any(losses < -1e-9):
        raise RuntimeError("Conversion produced energy instead of losses")
    return ChargingResult(
        edges,
        source_indices,
        session_ids,
        site_ids,
        connected,
        requested,
        grid,
        connector,
        battery,
        energy,
        losses,
        site_ev,
        base,
        pv,
        pv_used,
        pv - pv_used,
        imports,
        exports,
        costs,
        emissions,
        tuple(outcomes),
        tuple(violations),
        "schedule" if schedule is not None else "charge_to_departure_target",
    )
