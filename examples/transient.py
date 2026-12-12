"""Check the series RL response at each native time stamp."""

import argparse
import math
import tempfile
from pathlib import Path

from chargegrid import (
    EmtChannel,
    EmtEngineConfig,
    EmtEpisodeRequest,
    EmtModelSpec,
    run_emt_episode,
)


def reference(t):
    tau, ramp = 0.01, 0.001
    u = min(t, ramp)
    return 12 * (u + tau * math.expm1(-u / tau) * math.exp(-(t - u) / tau)) / ramp


def check(engine, step, folder):
    spice = engine == "ngspice"
    channel = EmtChannel(
        "current",
        "i(lstore)" if spice else "amps",
        "current",
        "A",
        "coil",
        "toward ground",
    )
    model = EmtModelSpec(
        "ramp",
        str(Path(__file__).resolve().parent),
        "ramp.cir" if spice else "ramp.py",
        "ngspice_circuit" if spice else "dpsim_python",
        (channel,),
    )
    result = run_emt_episode(
        EmtEpisodeRequest(model, 0.05, step, step),
        folder,
        config=EmtEngineConfig(engine),
    )
    if not result.successful:
        raise RuntimeError(result.diagnostic or result.execution_status)
    errors = [
        abs(i - reference(t))
        for i, t in zip(result.channel("current").values, result.time_s, strict=True)
    ]
    print(engine, result.engine.version, step, len(errors), f"{max(errors):.8g} A")
    return max(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=["ngspice", "dpsim"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        for us in (100, 50, 25):
            if check(args.engine, us / 1e6, Path(root) / str(us)) > 0.01:
                raise SystemExit("Current error exceeds 10 mA")
