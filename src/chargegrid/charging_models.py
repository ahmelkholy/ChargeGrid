"""Validated equipment and session contracts, independent of geography or papers.

Power is in kW, battery energy in kWh, relative time in hours and SOC in [0, 1].
Connector IDs are user-defined capabilities, not protocol certification claims.
Equipment models separate grid, connector and battery measurement boundaries.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real


def _number(
    value: float,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    positive: bool = False,
) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, Real)
        or not math.isfinite(value)
    ):
        raise ValueError(f"{name} must be a finite number")
    if positive and value <= 0 or minimum is not None and value < minimum:
        raise ValueError(f"{name} is below its allowed range")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} exceeds its allowed range")
    return float(value)


def _identifier(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(
            f"{name} must be a nonempty string without surrounding whitespace"
        )


def _items(
    values, expected_type: type | tuple[type, ...], name: str, *, nonempty: bool = True
) -> tuple:
    if not isinstance(values, (tuple, list)):
        raise ValueError(f"{name} must be a sequence")
    items = tuple(values)
    if nonempty and not items or any(not isinstance(v, expected_type) for v in items):
        raise ValueError(f"{name} contains invalid element types or is empty")
    return items


def _unique(values: tuple, attribute: str, name: str) -> dict:
    indexed = {getattr(v, attribute): v for v in values}
    if len(indexed) != len(values):
        raise ValueError(f"Duplicate IDs in {name}")
    return indexed


@dataclass(frozen=True, slots=True)
class TimeGrid:
    """Interval boundaries; durations may vary and the horizon may span days."""

    edges_hours: tuple[float, ...]

    def __post_init__(self) -> None:
        values = tuple(
            _number(v, "time edge")
            for v in _items(self.edges_hours, Real, "edges_hours")
        )
        if len(values) < 2 or any(b <= a for a, b in zip(values, values[1:])):
            raise ValueError(
                "Time edges must be strictly increasing with at least two boundaries"
            )
        for a, b in zip(values, values[1:]):
            _number(b - a, "interval duration", positive=True)
        object.__setattr__(self, "edges_hours", values)

    @property
    def n_steps(self) -> int:
        return len(self.edges_hours) - 1

    @property
    def durations_hours(self) -> tuple[float, ...]:
        return tuple(b - a for a, b in zip(self.edges_hours, self.edges_hours[1:]))


@dataclass(frozen=True, slots=True)
class ConnectorSpec:
    connector_id: str
    current_type: str

    def __post_init__(self) -> None:
        _identifier(self.connector_id, "connector_id")
        if not isinstance(self.current_type, str) or self.current_type not in {
            "ac",
            "dc",
        }:
            raise ValueError("current_type must be ac or dc")


@dataclass(frozen=True, slots=True)
class VehicleInterface:
    """Vehicle inlet limits; efficiency converts connector power to/from battery."""

    connector_id: str
    max_charge_kw: float
    max_discharge_kw: float = 0.0
    charge_efficiency: float = 1.0
    discharge_efficiency: float = 1.0

    def __post_init__(self) -> None:
        _identifier(self.connector_id, "connector_id")
        _number(self.max_charge_kw, "interface max_charge_kw", positive=True)
        _number(self.max_discharge_kw, "interface max_discharge_kw", minimum=0)
        for name in ("charge_efficiency", "discharge_efficiency"):
            _number(getattr(self, name), name, positive=True, maximum=1)


@dataclass(frozen=True, slots=True)
class VehicleSpec:
    """User-defined vehicle type with battery-side power and energy bounds."""

    vehicle_type_id: str
    battery_capacity_kwh: float
    max_battery_charge_kw: float
    interfaces: tuple[VehicleInterface, ...]
    max_battery_discharge_kw: float = 0.0
    min_soc: float = 0.0
    max_soc: float = 1.0
    throughput_cost_per_kwh: float = 0.0

    def __post_init__(self) -> None:
        _identifier(self.vehicle_type_id, "vehicle_type_id")
        _number(self.battery_capacity_kwh, "battery_capacity_kwh", positive=True)
        _number(self.max_battery_charge_kw, "max_battery_charge_kw", positive=True)
        _number(self.max_battery_discharge_kw, "max_battery_discharge_kw", minimum=0)
        _number(self.throughput_cost_per_kwh, "throughput_cost_per_kwh", minimum=0)
        _number(self.min_soc, "min_soc", minimum=0, maximum=1)
        _number(self.max_soc, "max_soc", minimum=0, maximum=1)
        if self.min_soc >= self.max_soc:
            raise ValueError("min_soc must be less than max_soc")
        interfaces = _items(self.interfaces, VehicleInterface, "interfaces")
        _unique(interfaces, "connector_id", "vehicle interfaces")
        object.__setattr__(self, "interfaces", interfaces)

    def interface(self, connector_id: str) -> VehicleInterface:
        for interface in self.interfaces:
            if interface.connector_id == connector_id:
                return interface
        raise ValueError(
            f"Vehicle {self.vehicle_type_id} has no interface {connector_id}"
        )


@dataclass(frozen=True, slots=True)
class ChargerSpec:
    """One outlet model. Converter efficiencies relate grid and connector power.

    Multiple connector options share one physical port; simultaneous outlets
    must be declared as separate ChargingPort instances.
    """

    charger_type_id: str
    current_type: str
    connector_ids: tuple[str, ...]
    max_grid_import_kw: float
    max_connector_charge_kw: float
    max_grid_export_kw: float = 0.0
    max_connector_discharge_kw: float = 0.0
    charge_efficiency: float = 1.0
    discharge_efficiency: float = 1.0

    def __post_init__(self) -> None:
        _identifier(self.charger_type_id, "charger_type_id")
        if not isinstance(self.current_type, str) or self.current_type not in {
            "ac",
            "dc",
        }:
            raise ValueError("current_type must be ac or dc")
        connectors = _items(self.connector_ids, str, "connector_ids")
        for name in connectors:
            _identifier(name, "connector_id")
        if len(set(connectors)) != len(connectors):
            raise ValueError("Duplicate charger connector IDs")
        object.__setattr__(self, "connector_ids", connectors)
        for name in ("max_grid_import_kw", "max_connector_charge_kw"):
            _number(getattr(self, name), name, positive=True)
        for name in ("max_grid_export_kw", "max_connector_discharge_kw"):
            _number(getattr(self, name), name, minimum=0)
        for name in ("charge_efficiency", "discharge_efficiency"):
            _number(getattr(self, name), name, positive=True, maximum=1)


@dataclass(frozen=True, slots=True)
class ChargingPort:
    port_id: str
    charger_type_id: str
    site_id: str

    def __post_init__(self) -> None:
        for name in ("port_id", "charger_type_id", "site_id"):
            _identifier(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class ChargingSession:
    """Connection is [arrival_hour, departure_hour); input SOC is at arrival.

    Repeated sessions may reference the same physical vehicle_id, with each
    arrival SOC supplied by a travel/data adapter. Trips are not inferred here.
    """

    session_id: str
    vehicle_id: str
    vehicle_type_id: str
    port_id: str
    connector_id: str
    arrival_hour: float
    departure_hour: float
    initial_soc: float
    required_departure_soc: float
    allow_v2g: bool = False
    reserve_soc: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "session_id",
            "vehicle_id",
            "vehicle_type_id",
            "port_id",
            "connector_id",
        ):
            _identifier(getattr(self, name), name)
        _number(self.arrival_hour, "arrival_hour")
        _number(self.departure_hour, "departure_hour")
        if self.departure_hour <= self.arrival_hour:
            raise ValueError("Departure must follow arrival")
        for name in ("initial_soc", "required_departure_soc", "reserve_soc"):
            _number(getattr(self, name), name, minimum=0, maximum=1)
        if type(self.allow_v2g) is not bool:
            raise ValueError("allow_v2g must be an explicit boolean")


@dataclass(frozen=True, slots=True)
class SiteProfile:
    """Piecewise-constant site profiles on the scenario's input TimeGrid.

    Import/export limits are net active power at the site grid connection.
    PV is available AC-side power. Defaults mean zero load/PV/price/emissions
    and no derating; resolved experiments record these assumptions explicitly.
    Negative purchase/sale prices are permitted. Carbon is gross-import only.
    """

    site_id: str
    import_limit_kw: tuple[float, ...]
    export_limit_kw: tuple[float, ...] | None = None
    base_load_kw: tuple[float, ...] | None = None
    pv_available_kw: tuple[float, ...] | None = None
    import_price_per_kwh: tuple[float, ...] | None = None
    export_price_per_kwh: tuple[float, ...] | None = None
    import_carbon_kg_per_kwh: tuple[float, ...] | None = None
    charger_power_derating: tuple[float, ...] | None = None
    reactive_power_kvar: tuple[float, ...] | None = None
    grid_bus: str | int | None = None
    transport_node: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.site_id, "site_id")
        base = _items(self.import_limit_kw, Real, "import_limit_kw")
        for name in (
            "import_limit_kw",
            "export_limit_kw",
            "base_load_kw",
            "pv_available_kw",
            "import_price_per_kwh",
            "export_price_per_kwh",
            "import_carbon_kg_per_kwh",
            "charger_power_derating",
            "reactive_power_kvar",
        ):
            value = getattr(self, name)
            if value is None:
                value = (1.0 if name == "charger_power_derating" else 0.0,) * len(base)
            value = _items(value, Real, name)
            if len(value) != len(base):
                raise ValueError(f"{name} must match site time dimension")
            minimum = None if "price" in name or name == "reactive_power_kvar" else 0
            maximum = 1 if name == "charger_power_derating" else None
            normalized = tuple(
                _number(v, name, minimum=minimum, maximum=maximum) for v in value
            )
            object.__setattr__(self, name, normalized)
        if self.grid_bus is not None:
            if type(self.grid_bus) not in (str, int):
                raise ValueError("grid_bus must be a string, integer, or None")
            if isinstance(self.grid_bus, str):
                _identifier(self.grid_bus, "grid_bus")
        if self.transport_node is not None:
            _identifier(self.transport_node, "transport_node")


@dataclass(frozen=True, slots=True)
class StationaryStorageSpec:
    """An installed constant-efficiency battery at a declared site AC meter.

    Positive terminal power charges storage. Ratings are grid-side kW; energy
    bounds and throughput cost apply at the stored-energy boundary. Initial
    energy is supplied as a separate operating state.
    """

    storage_id: str
    site_id: str
    energy_capacity_kwh: float
    max_grid_charge_kw: float
    max_grid_discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float
    min_energy_kwh: float = 0.0
    max_energy_kwh: float | None = None
    throughput_cost_per_kwh: float = 0.0
    label: str = ""

    def __post_init__(self):
        _identifier(self.storage_id, "storage_id")
        _identifier(self.site_id, "storage site_id")
        capacity = _number(
            self.energy_capacity_kwh, "energy_capacity_kwh", positive=True
        )
        object.__setattr__(self, "energy_capacity_kwh", capacity)
        ceiling = capacity if self.max_energy_kwh is None else self.max_energy_kwh
        for name, value in (
            ("min_energy_kwh", self.min_energy_kwh),
            ("max_energy_kwh", ceiling),
        ):
            object.__setattr__(
                self, name, _number(value, name, minimum=0, maximum=capacity)
            )
        if self.min_energy_kwh > self.max_energy_kwh:
            raise ValueError("Storage energy reserve exceeds its operating maximum")
        for name in (
            "max_grid_charge_kw",
            "max_grid_discharge_kw",
            "throughput_cost_per_kwh",
        ):
            object.__setattr__(
                self, name, _number(getattr(self, name), name, minimum=0)
            )
        for name in ("charge_efficiency", "discharge_efficiency"):
            object.__setattr__(
                self, name, _number(getattr(self, name), name, positive=True, maximum=1)
            )
        if not isinstance(self.label, str):
            raise ValueError("Storage label must be text")


@dataclass(frozen=True, slots=True)
class ChargingScenario:
    time: TimeGrid
    connectors: tuple[ConnectorSpec, ...]
    vehicles: tuple[VehicleSpec, ...]
    chargers: tuple[ChargerSpec, ...]
    ports: tuple[ChargingPort, ...]
    sites: tuple[SiteProfile, ...]
    sessions: tuple[ChargingSession, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("Only charging scenario schema_version 1 is supported")
        if not isinstance(self.time, TimeGrid):
            raise ValueError("time must be a TimeGrid")
        indexed = {}
        for name, kind, key in (
            ("connectors", ConnectorSpec, "connector_id"),
            ("vehicles", VehicleSpec, "vehicle_type_id"),
            ("chargers", ChargerSpec, "charger_type_id"),
            ("ports", ChargingPort, "port_id"),
            ("sites", SiteProfile, "site_id"),
            ("sessions", ChargingSession, "session_id"),
        ):
            items = _items(getattr(self, name), kind, name, nonempty=name == "sites")
            object.__setattr__(self, name, items)
            indexed[name] = _unique(items, key, name)
        for site in self.sites:
            if len(site.import_limit_kw) != self.time.n_steps:
                raise ValueError("Site profiles must match the scenario time grid")
        for vehicle in self.vehicles:
            if any(
                i.connector_id not in indexed["connectors"] for i in vehicle.interfaces
            ):
                raise ValueError(
                    "Vehicle interfaces must reference declared connectors"
                )
        for charger in self.chargers:
            for name in charger.connector_ids:
                if (
                    name not in indexed["connectors"]
                    or indexed["connectors"][name].current_type != charger.current_type
                ):
                    raise ValueError(
                        "Charger connectors must be declared and match its current type"
                    )
        for port in self.ports:
            if (
                port.charger_type_id not in indexed["chargers"]
                or port.site_id not in indexed["sites"]
            ):
                raise ValueError(
                    "Ports must reference declared charger types and sites"
                )
        by_port: dict[str, list[ChargingSession]] = {}
        by_vehicle: dict[str, list[ChargingSession]] = {}
        for session in self.sessions:
            if (
                session.vehicle_type_id not in indexed["vehicles"]
                or session.port_id not in indexed["ports"]
            ):
                raise ValueError(
                    "Sessions must reference declared vehicle types and ports"
                )
            vehicle = indexed["vehicles"][session.vehicle_type_id]
            charger = indexed["chargers"][
                indexed["ports"][session.port_id].charger_type_id
            ]
            vehicle.interface(session.connector_id)
            if session.connector_id not in charger.connector_ids:
                raise ValueError(
                    "Session connector is incompatible with the selected charger"
                )
            for soc in (session.initial_soc, session.required_departure_soc):
                if not vehicle.min_soc <= soc <= vehicle.max_soc:
                    raise ValueError(
                        "Session initial/required SOC must respect vehicle bounds"
                    )
            if session.reserve_soc > vehicle.max_soc:
                raise ValueError("Session reserve SOC exceeds vehicle maximum")
            if (
                session.arrival_hour < self.time.edges_hours[0]
                or session.departure_hour > self.time.edges_hours[-1]
            ):
                raise ValueError(
                    "Full session windows must lie inside the simulation horizon"
                )
            by_port.setdefault(session.port_id, []).append(session)
            by_vehicle.setdefault(session.vehicle_id, []).append(session)
        for group in (*by_port.values(), *by_vehicle.values()):
            ordered = sorted(group, key=lambda s: s.arrival_hour)
            if any(
                a.departure_hour > b.arrival_hour for a, b in zip(ordered, ordered[1:])
            ):
                raise ValueError(
                    "Sessions cannot overlap on the same port or physical vehicle"
                )
        for group in by_vehicle.values():
            if len({s.vehicle_type_id for s in group}) > 1:
                raise ValueError("A physical vehicle must retain the same vehicle type")


@dataclass(frozen=True, slots=True)
class PowerSchedule:
    """Signed grid-side kW per session and input interval; positive is G2V."""

    session_ids: tuple[str, ...]
    grid_power_kw: tuple[tuple[float, ...], ...]

    def __post_init__(self) -> None:
        ids = _items(self.session_ids, str, "session_ids", nonempty=False)
        for name in ids:
            _identifier(name, "session_id")
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate schedule session IDs")
        rows = _items(
            self.grid_power_kw, (list, tuple), "grid_power_kw", nonempty=False
        )
        if len(rows) != len(ids):
            raise ValueError("Schedule rows must match session IDs")
        normalized = tuple(
            tuple(_number(v, "scheduled power") for v in row) for row in rows
        )
        if normalized and (
            not normalized[0] or len({len(row) for row in normalized}) > 1
        ):
            raise ValueError("Schedule rows must share a nonempty time dimension")
        object.__setattr__(self, "session_ids", ids)
        object.__setattr__(self, "grid_power_kw", normalized)
