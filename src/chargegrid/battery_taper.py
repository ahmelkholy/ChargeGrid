"""Analytic battery charging with a constant-power / linear-SOC acceptance curve.

Power is signed into the vehicle, in kW; stored energy is in kWh; time is in
hours. For capacity C, battery charge rating M and transition SOC a, acceptance
is min(M, M * (C - E) / (C * (1 - a))). A constant grid request P supplies at
most eta_charge * P to the battery. Thus lower requests move the actual taper
transition above a. The taper approaches physical SOC=1 asymptotically;
min_soc/max_soc are independent operational cutoffs.

Discharge is a separate constant-power extension, with its own battery rating
and efficiency. No discharge taper, standby load, temperature, aging, charger
allocation, V2G permission or AC-network feasibility is inferred here. Callers
must intersect equipment/site limits and permissions before supplying a request.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .charging_models import _number


@dataclass(frozen=True, slots=True)
class TaperBatterySpec:
    """Battery-side ratings and aggregate grid-to/from-battery efficiencies.

    The transition is defined against physical capacity, even when max_soc < 1.
    Efficiencies combine all conversion stages between the selected grid meter
    and stored battery energy. Ratings do not declare vehicle/charger consent.
    """

    battery_capacity_kwh: float
    max_battery_charge_kw: float
    transition_soc: float = 0.8
    max_battery_discharge_kw: float = 0.0
    min_soc: float = 0.0
    max_soc: float = 1.0
    charge_efficiency: float = 1.0
    discharge_efficiency: float = 1.0

    def __post_init__(self) -> None:
        for name in ("battery_capacity_kwh", "max_battery_charge_kw"):
            object.__setattr__(
                self, name, _number(getattr(self, name), name, positive=True)
            )
        name = "max_battery_discharge_kw"
        object.__setattr__(self, name, _number(getattr(self, name), name, minimum=0))
        for name in ("transition_soc", "min_soc", "max_soc"):
            value = _number(getattr(self, name), name, minimum=0, maximum=1)
            object.__setattr__(self, name, value)
        if self.transition_soc >= 1:
            raise ValueError("transition_soc must be less than 1")
        if self.min_soc >= self.max_soc:
            raise ValueError("min_soc must be less than max_soc")
        for name in ("charge_efficiency", "discharge_efficiency"):
            value = _number(getattr(self, name), name, positive=True, maximum=1)
            object.__setattr__(self, name, value)
        if self.min_energy_kwh >= self.max_energy_kwh:
            raise ValueError(
                "SOC bounds must yield distinct representable battery energies"
            )
        _number(self._taper_span_kwh, "taper energy span", positive=True)
        _number(self._decay_per_hour, "taper decay rate", positive=True)

    @property
    def min_energy_kwh(self) -> float:
        return self.battery_capacity_kwh * self.min_soc

    @property
    def max_energy_kwh(self) -> float:
        return self.battery_capacity_kwh * self.max_soc

    @property
    def _taper_span_kwh(self) -> float:
        return self.battery_capacity_kwh * (1 - self.transition_soc)

    @property
    def _decay_per_hour(self) -> float:
        return self.max_battery_charge_kw / self._taper_span_kwh


@dataclass(frozen=True, slots=True)
class PowerInterval:
    """Average and instantaneous signed power over one constant-request interval.

    Start is immediately after applying the request. End includes any target or
    bound cutoff occurring exactly at the endpoint. Extrema include both ends;
    this primitive's power is monotone between them. Export is negative, so use
    peak_absolute_kw (or minimum_kw) when checking export loading. Average power
    is an energy-accounting quantity and must not substitute for instantaneous
    grid peaks. Per-battery extrema alone do not specify coincident site peaks.
    """

    average_kw: float
    start_kw: float
    end_kw: float
    minimum_kw: float
    maximum_kw: float

    @property
    def peak_absolute_kw(self) -> float:
        return max(abs(self.minimum_kw), abs(self.maximum_kw))


@dataclass(frozen=True, slots=True)
class TaperStepResult:
    """Integrated energies and powers; battery/grid energies are signed inward.

    time_to_target_hours is None when no target was supplied and math.inf when
    unattainable. target_reached follows analytic time, not a rounded SOC test.
    Stored energy and integrated energy can differ by floating-point roundoff.
    """

    initial_energy_kwh: float
    final_energy_kwh: float
    battery_energy_delta_kwh: float
    grid_energy_kwh: float
    conversion_loss_kwh: float
    duration_hours: float
    grid_power: PowerInterval
    battery_power: PowerInterval
    time_to_target_hours: float | None
    target_reached: bool | None


def _inputs(
    spec: TaperBatterySpec,
    initial_energy_kwh: float,
    requested_grid_power_kw: float,
    target_energy_kwh: float | None,
) -> tuple[float, float, float | None]:
    if not isinstance(spec, TaperBatterySpec):
        raise ValueError("spec must be a TaperBatterySpec")
    initial = _number(
        initial_energy_kwh,
        "initial_energy_kwh",
        minimum=spec.min_energy_kwh,
        maximum=spec.max_energy_kwh,
    )
    request = _number(requested_grid_power_kw, "requested_grid_power_kw")
    target = None
    if target_energy_kwh is not None:
        target = _number(
            target_energy_kwh,
            "target_energy_kwh",
            minimum=spec.min_energy_kwh,
            maximum=spec.max_energy_kwh,
        )
    return initial, request, target


def _charge_limit(spec: TaperBatterySpec, request: float) -> float:
    return min(request * spec.charge_efficiency, spec.max_battery_charge_kw)


def _transition_energy(spec: TaperBatterySpec, charge_limit: float) -> float:
    return spec.battery_capacity_kwh - spec._taper_span_kwh * (
        charge_limit / spec.max_battery_charge_kw
    )


def _battery_power(
    spec: TaperBatterySpec,
    energy: float,
    request: float,
    *,
    before_cutoff: bool = False,
) -> float:
    if request > 0 and (energy < spec.max_energy_kwh or before_cutoff):
        fraction = min((spec.battery_capacity_kwh - energy) / spec._taper_span_kwh, 1.0)
        return min(_charge_limit(spec, request), spec.max_battery_charge_kw * fraction)
    if request < 0 and (energy > spec.min_energy_kwh or before_cutoff):
        return -min(-request / spec.discharge_efficiency, spec.max_battery_discharge_kw)
    return 0.0


def grid_power_before_cutoff(
    spec: TaperBatterySpec, *, energy_kwh: float, requested_grid_power_kw: float
) -> float:
    """Left-limit grid power at a reached energy under the held request.

    This evaluates the same acceptance/efficiency law as advance_battery, before
    applying an operational SOC or external target cutoff. It is useful at a
    joint event boundary, not a command to continue beyond that energy. At
    physical SOC=1 the charge acceptance is still zero.
    """
    energy, request, _ = _inputs(spec, energy_kwh, requested_grid_power_kw, None)
    power = _battery_power(spec, energy, request, before_cutoff=True)
    return (
        power / spec.charge_efficiency
        if request > 0
        else power * spec.discharge_efficiency
    )


def _target_time(
    spec: TaperBatterySpec, initial: float, request: float, target: float
) -> float:
    if initial == target:
        return 0.0
    if request > 0:
        if initial > target:
            return 0.0
        rate = _charge_limit(spec, request)
        if rate == 0 or target == spec.battery_capacity_kwh:
            return math.inf
        transition = _transition_energy(spec, rate)
        if target <= transition:
            return (target - initial) / rate
        constant_time = max(transition - initial, 0.0) / rate
        tail_start = max(initial, transition)
        # log1p retains precision for nearby states; log differences avoid an
        # overflowing headroom ratio when the target is very close to full.
        ratio = (target - tail_start) / (spec.battery_capacity_kwh - target)
        logarithm = (
            math.log1p(ratio)
            if math.isfinite(ratio)
            else math.log(spec.battery_capacity_kwh - tail_start)
            - math.log(spec.battery_capacity_kwh - target)
        )
        return constant_time + logarithm / spec._decay_per_hour
    if request < 0:
        if initial < target:
            return 0.0
        rate = min(-request / spec.discharge_efficiency, spec.max_battery_discharge_kw)
        return (initial - target) / rate if rate > 0 else math.inf
    return math.inf


def time_to_target(
    spec: TaperBatterySpec,
    *,
    initial_energy_kwh: float,
    target_energy_kwh: float,
    requested_grid_power_kw: float,
) -> float:
    """Hours to a directional target under a constant request, or math.inf.

    Charging attains E >= target; discharging attains E <= target. An already
    satisfied directional target takes zero time, even when discharge is
    disabled. With a zero request, only an already-equal target is attained.
    Exact physical capacity takes infinite time when charging from below;
    operational max_soc < 1 is reached in finite time for a positive request.
    """
    initial, request, target = _inputs(
        spec, initial_energy_kwh, requested_grid_power_kw, target_energy_kwh
    )
    if target is None:
        raise ValueError("target_energy_kwh is required")
    return _target_time(spec, initial, request, target)


def _charge_energy(
    spec: TaperBatterySpec, initial: float, request: float, duration: float
) -> float:
    rate = _charge_limit(spec, request)
    if rate == 0:
        return 0.0
    transition = _transition_energy(spec, rate)
    constant_energy = max(transition - initial, 0.0)
    constant_time = constant_energy / rate
    if duration <= constant_time:
        return rate * duration
    headroom = spec.battery_capacity_kwh - max(initial, transition)
    exponent = -spec._decay_per_hour * (duration - constant_time)
    return constant_energy + headroom * -math.expm1(exponent)


def _power_interval(average: float, start: float, end: float) -> PowerInterval:
    return PowerInterval(average, start, end, min(start, end), max(start, end))


def _time_reached(duration: float, target_time: float) -> bool:
    """Compare finite event times with a bounded floating-point endpoint margin."""
    return math.isfinite(target_time) and (
        duration >= target_time
        or target_time - duration <= 8 * max(math.ulp(duration), math.ulp(target_time))
    )


def advance_battery(
    spec: TaperBatterySpec,
    *,
    initial_energy_kwh: float,
    requested_grid_power_kw: float,
    duration_hours: float,
    target_energy_kwh: float | None = None,
) -> TaperStepResult:
    """Integrate a constant signed grid request, stopping at a bound or target.

    Positive requests charge with continuous SOC taper. Negative requests use
    constant battery discharge power. A supplied target is a directional stop
    condition as documented by time_to_target; an already-satisfied target
    holds the initial state. Duration must be finite and strictly positive.

    The analytic solution is independent of time subdivision up to floating-
    point precision. After exponential roundoff, finite charging from below
    physical capacity retains the nearest representable energy below capacity.
    This numerical floor does not make an exact-full target attainable.
    Finite stop times within eight ULPs of the interval duration share the
    endpoint, keeping the stop state, end power and event flag consistent.
    """
    initial, request, target = _inputs(
        spec, initial_energy_kwh, requested_grid_power_kw, target_energy_kwh
    )
    duration = _number(duration_hours, "duration_hours", positive=True)
    target_time = (
        None if target is None else _target_time(spec, initial, request, target)
    )
    stop_energy = (
        target
        if target is not None
        else spec.max_energy_kwh
        if request >= 0
        else spec.min_energy_kwh
    )
    stop_time = _target_time(spec, initial, request, stop_energy)
    start_power = _battery_power(spec, initial, request) if stop_time > 0 else 0.0
    if start_power == 0:
        delta, final, end_power = 0.0, initial, 0.0
    elif _time_reached(duration, stop_time):
        final = stop_energy
        delta, end_power = final - initial, 0.0
    else:
        delta = (
            _charge_energy(spec, initial, request, duration)
            if request > 0
            else start_power * duration
        )
        final = min(max(initial + delta, spec.min_energy_kwh), spec.max_energy_kwh)
        if request > 0 and final >= spec.battery_capacity_kwh:
            final = math.nextafter(spec.battery_capacity_kwh, initial)
            delta = final - initial
        end_power = _battery_power(spec, final, request)

    def to_grid(value: float) -> float:
        return (
            value / spec.charge_efficiency
            if request > 0
            else value * spec.discharge_efficiency
        )

    grid_energy = to_grid(delta)
    average = delta / duration
    grid_average = grid_energy / duration
    loss = grid_energy - delta
    grid_start, grid_end = to_grid(start_power), to_grid(end_power)
    for value, name in (
        (grid_energy, "grid energy"),
        (grid_average, "average grid power"),
        (grid_start, "starting grid power"),
        (grid_end, "ending grid power"),
    ):
        _number(value, name)
    return TaperStepResult(
        initial_energy_kwh=initial,
        final_energy_kwh=final,
        battery_energy_delta_kwh=delta,
        grid_energy_kwh=grid_energy,
        conversion_loss_kwh=loss,
        duration_hours=duration,
        grid_power=_power_interval(grid_average, grid_start, grid_end),
        battery_power=_power_interval(average, start_power, end_power),
        time_to_target_hours=target_time,
        target_reached=(
            None if target_time is None else _time_reached(duration, target_time)
        ),
    )
