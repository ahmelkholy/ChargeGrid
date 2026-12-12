"""DC series circuit for the native DPsim EMT solver."""


def build_model(episode):
    import dpsimpy as dp

    ground = dp.emt.SimNode.gnd
    a, b = [dp.emt.SimNode(name, dp.PhaseType.DC) for name in ("source", "coil")]
    for node in (a, b):
        node.set_initial_voltage(0j)
    drive = dp.emt.dc.VoltageSource("drive")
    drive.set_parameters(0.0)
    drive.connect([ground, a])
    load = dp.emt.dc.Resistor("load")
    load.set_parameters(2.0)
    load.connect([b, a])
    coil = dp.emt.dc.Inductor("coilL")
    coil.set_parameters(0.02, 0.0)
    coil.connect([ground, b])

    def update(seconds):
        drive.set_parameters(24 * min(1.0, seconds / 0.001))

    network = dp.SystemTopology(0.0, [ground, a, b], [drive, load, coil])
    return network, {"amps": (coil, "i_intf")}, update
