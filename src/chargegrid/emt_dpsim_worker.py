"""Isolated native DPsim worker; runs with the configured external interpreter.

No parent-package import is required in that interpreter. A trusted model's
build_model(episode_dict) returns (SystemTopology, signal_bindings[, before_step]).
Bindings map native CSV labels to (native_component, attribute_name). The optional
callback sets native inputs at the next solver time; it must not integrate physics.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path


def main() -> None:
    import dpsimpy

    request_file, output_dir = map(Path, sys.argv[1:3])
    episode = json.loads(request_file.read_text(encoding="utf-8"))["episode"]
    entry = output_dir / "model" / episode["model"]["entry_file"]
    # Local native model imports remain inside this dedicated subprocess.
    sys.path.insert(0, str(entry.parent))
    spec = importlib.util.spec_from_file_location("chargegrid_native_emt_model", entry)
    model = importlib.util.module_from_spec(spec)
    # Dataclasses with postponed annotations resolve their defining module.
    sys.modules[spec.name] = model
    spec.loader.exec_module(model)
    built = model.build_model(episode)
    if not isinstance(built, tuple) or len(built) not in {2, 3}:
        raise ValueError("build_model must return (system, bindings[, before_step])")
    system, bindings = built[:2]
    before_step = built[2] if len(built) == 3 else None
    if not isinstance(bindings, dict) or not bindings:
        raise ValueError("Native DPsim model must declare signal bindings")
    dpsimpy.Logger.set_log_dir(str(output_dir))
    logger = dpsimpy.Logger("native")
    for label, (component, attribute) in bindings.items():
        logger.log_attribute(label, attribute, component)
    simulation = dpsimpy.Simulation("episode", dpsimpy.LogLevel.info)
    simulation.set_domain(dpsimpy.Domain.EMT)
    simulation.set_solver(dpsimpy.Solver.MNA)
    simulation.set_system(system)
    # Native switches and variable state-space components change the MNA stamp.
    simulation.do_system_matrix_recomputation(True)
    dt, stop = episode["max_step_s"], episode["stop_time_s"]
    simulation.set_time_step(dt)
    # The adapter advances an integer number of steps. Give the native iterator
    # half a step of stop guard so floating-point accumulation cannot suppress
    # the final requested step; no extra step is actually executed or exported.
    simulation.set_final_time(stop + dt / 2)
    simulation.add_logger(logger)
    simulation.start()  # Native logger records initialized state at t=0.
    current = dt
    try:
        for _ in range(round(stop / dt)):
            if before_step is not None:
                before_step(current)
            next_time = simulation.next()
            if next_time <= current:
                raise RuntimeError(
                    "Native DPsim iterator stopped before requested time coverage"
                )
            current = next_time
    finally:
        simulation.stop()
    with (output_dir / "native.csv").open(newline="", encoding="utf-8") as file:
        reader = csv.reader(file, skipinitialspace=True)
        header = [name.strip() for name in next(reader)]
        if len(header) != len(set(header)) or header[0] != "time":
            raise ValueError("Unexpected DPsim native CSV header")
        rows = [[float(value) for value in row] for row in reader if row]
    if not rows or any(len(row) != len(header) for row in rows):
        raise ValueError("Incomplete DPsim native CSV rows")
    data = {
        "time_s": [row[0] for row in rows],
        "signals": {
            name: [row[i] for row in rows] for i, name in enumerate(header) if i
        },
        "diagnostics": [
            "Native DPsim Domain.EMT, Solver.MNA, fixed-step trapezoidal component models",
            "Native model initializes states; optional input callback runs before the next native step",
            "Bounded integer step count; native final-time guard does not add an output step",
            "Native fixed-step MNA; generic adaptive convergence tolerances do not control this solver",
        ],
    }
    (output_dir / "native.json").write_text(
        json.dumps(data, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
