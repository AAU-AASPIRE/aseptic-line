"""Modbus TCP simulator of a module's equipment, driven by the ``sim`` sections of its spec.

Every IO point with a Modbus address is a register: coils (c) and holding registers (h) are
written by FORTE, discrete inputs (d) and input registers (i) are computed here. Kinematics per
equipment item (``sim`` in cell/modules/*.yaml):

``axis``   a position 0..1 moved by two BOOL outputs (``forward`` increases it) in ``travel_s``
           seconds; ``speed`` (an LREAL output) scales the rate relative to ``nominal``; the axis
           starts moving only after an output has been on for ``dead_s`` (so brake pulses do not
           move it); ``switches`` are inputs that are TRUE at their end position (0 or 1);
           ``position: {input, span}`` publishes the position as an LREAL input (0..span).
``stepper`` a position in the item's own unit, moved at ``speed`` units per second while the
           ``step`` output (an LREAL: the pulses) is on and, if named, ``enable``; with the
           ``direction`` output on it increases, else it decreases; it stays within 0..``travel``;
           ``switches`` are inputs that are TRUE at their position (an end of the travel). For a
           counted position (the spec's ``steps_per_unit``) it is the PWM channel too: it counts the
           pulses at the step output's rate into the position's ``steps`` input (modulo 65536) and
           stops a run after the ``budget`` output's steps, as FORTE's pwmsysfs does; a run is the
           step output from on until off. ``speed`` is the axis's real one: its real steps per unit
           are the rate over it, which a spec can state wrongly.
``servo``  records the angle of an LREAL output (None while it is off).
``camera`` a camera with its image evaluation, as modpy simulates it (modpy.camera): the verdict ``seconds``
           after Trigger; the vials in ``bad`` (counted from 1) do not pass; FailNext and SetEvery as the real one.
``values`` constant values of inputs.

    python cell/sim/module_sim.py cell/modules/filling.yaml [--port 1502]
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import multiprocessing
from pathlib import Path
import socket
import threading
import time

from modgen.spec import ModuleSpec, load
from modpy.camera import Camera, SimEye
from modpy.modbus import ModbusServer


class Axis:
    """One simulated axis."""
    def __init__(self, cfg):
        self.forward, self.backward = cfg["forward"], cfg["backward"]
        self.speed, self.nominal = cfg.get("speed"), float(cfg.get("nominal", 1.0))
        self.travel_s, self.dead_s = float(cfg["travel_s"]), float(cfg.get("dead_s", 0.0))
        self.position = float(cfg.get("start", 0.0))
        self.switches = {name: float(at) for name, at in cfg.get("switches", {}).items()}
        self.readout = cfg.get("position")
        self.on_since = None
        self.direction = 0


class Stepper:
    """One simulated stepper axis: its position is in the item's unit, not 0..1."""
    def __init__(self, cfg):
        self.step, self.direction, self.enable = cfg["step"], cfg["direction"], cfg.get("enable")
        self.speed, self.travel = float(cfg["speed"]), float(cfg["travel"])
        self.position = float(cfg.get("start", 0.0))
        self.switches = {name: float(at) for name, at in cfg.get("switches", {}).items()}
        self.steps = self.budget = None          # a counted position's step count and budget (ModuleSim)
        self.rate = 0.0                          # the step output's pulses per second
        self.count = self.run = 0.0              # pulses since start; of the run
        self.running = self.was_on = False


class ModuleSim:
    """Register image and kinematics of one module."""
    def __init__(self, spec: ModuleSpec):
        self.spec = spec
        self.lock = threading.Lock()
        self.bits = {}        # ("c"|"d", address) -> bool
        self.regs = {}        # ("h"|"i", address) -> int
        self.points = {}      # "<Equipment>.<Point>" -> (table, address)
        self.axes: dict[str, Axis | Stepper] = {}
        self.servos: dict[str, str] = {}
        self.cameras: dict[str, Camera] = {}
        self.values: dict[str, float] = {}
        self.trace: list[tuple[float, str, object]] = []   # (time, "<Eq>.<Output>", value) of every output change
        self.shoot_through = 0
        for eq_name, eq in spec.equipment.items():
            for name, io in [*eq.inputs.items(), *eq.outputs.items()]:
                if io.modbus:
                    table, address = io.modbus[0], int(io.modbus[1:])
                    self.points[f"{eq_name}.{name}"] = (table, address)
                    (self.bits if table in "cd" else self.regs)[(table, address)] = 0 if table in "hi" else False
            sim = eq.sim or {}
            if "axis" in sim:
                self.axes[eq_name] = Axis(sim["axis"])
            if "stepper" in sim:
                self.axes[eq_name] = stepper = Stepper(sim["stepper"])
                if eq.step_output() is not None:
                    stepper.steps, stepper.budget, stepper.rate = eq.position.steps, eq.position.budget, eq.step_rate()
            if "servo" in sim:
                self.servos[eq_name] = sim["servo"]["output"]
            if "camera" in sim:
                self.cameras[eq_name] = Camera(eq_name, eq, SimEye(sim["camera"] or {}), spec.module)
            for name, value in sim.get("values", {}).items():
                self.values[f"{eq_name}.{name}"] = value
        self.step(0.0)

    # --- values in engineering units -------------------------------------------------------
    def output(self, eq: str, name: str):
        """Current value of an output: bool, or the LREAL value (None when off, i.e. raw 0)."""
        table, address = self.points[f"{eq}.{name}"]
        if table == "c":
            return self.bits[(table, address)]
        raw = self.regs[(table, address)]
        out = self.spec.equipment[eq].outputs[name]
        return None if raw == 0 else (raw - out.bias) / out.gain

    def set_input(self, eq: str, name: str, value):
        """Set an input in engineering units."""
        key = f"{eq}.{name}"
        if key not in self.points:
            return
        table, address = self.points[key]
        if table == "d":
            self.bits[(table, address)] = bool(value)
        else:
            scale = self.spec.equipment[eq].inputs[name].scale
            self.regs[(table, address)] = max(0, min(65535, int(round(float(value) / scale))))

    def position(self, eq: str) -> float:
        """Axis position: 0..1, or in its own unit for a stepper."""
        with self.lock:
            return self.axes[eq].position

    def angle(self, eq: str):
        """Servo angle (None while off)."""
        with self.lock:
            return self.output(eq, self.servos[eq])

    def outputs_on(self):
        """Names of the outputs currently on."""
        with self.lock:
            on = []
            for key, (table, address) in self.points.items():
                if table == "c" and self.bits[(table, address)] or table == "h" and self.regs[(table, address)]:
                    on.append(key)
            return on

    # --- Modbus access ----------------------------------------------------------------------
    def read_bits(self, table, start, count):
        with self.lock:
            return [self.bits.get((table, a), False) for a in range(start, start + count)]

    def read_regs(self, table, start, count):
        with self.lock:
            return [self.regs.get((table, a), 0) for a in range(start, start + count)]

    def _record(self, table, address, value):
        name = next((k for k, v in self.points.items() if v == (table, address)), f"{table}{address}")
        eq, _, out = name.partition(".")
        if table == "h" and eq in self.spec.equipment and out in self.spec.equipment[eq].outputs:
            o = self.spec.equipment[eq].outputs[out]
            value = None if value == 0 else round((value - o.bias) / o.gain, 2)
        self.trace.append((time.monotonic(), name, value))

    def write_bit(self, address, value):
        with self.lock:
            if self.bits.get(("c", address)) != value:
                self._record("c", address, value)
            self.bits[("c", address)] = value
            for eq, axis in self.axes.items():
                if isinstance(axis, Axis) and self.output(eq, axis.forward) and self.output(eq, axis.backward):
                    self.shoot_through += 1

    def write_reg(self, address, value):
        with self.lock:
            if self.regs.get(("h", address)) != value:
                self._record("h", address, value)
            self.regs[("h", address)] = value

    # --- kinematics -------------------------------------------------------------------------
    def step(self, dt):
        """Advance the kinematics by ``dt`` seconds."""
        with self.lock:
            now = time.monotonic()
            for eq, axis in self.axes.items():
                if isinstance(axis, Stepper):
                    enabled = axis.enable is None or self.output(eq, axis.enable)
                    way = 1 if self.output(eq, axis.direction) else -1
                    if axis.steps is not None:              # the channel: a run, its budget, its count
                        on = bool(self.output(eq, axis.step))
                        if on and not axis.was_on:
                            axis.running, axis.run = True, 0.0
                        axis.running, axis.was_on = axis.running and on, on
                        if axis.running:
                            budget = self.output(eq, axis.budget) or 0.0
                            pulses = axis.rate * dt if not budget else min(axis.rate * dt, budget - axis.run)
                            axis.run += pulses
                            axis.count += pulses
                            if enabled:
                                axis.position = min(axis.travel, max(0.0, axis.position + way * pulses * axis.speed / axis.rate))
                            if budget and axis.run >= budget:
                                axis.running = False
                        self.set_input(eq, axis.steps, int(round(axis.count)) % 65536)
                    elif self.output(eq, axis.step) and enabled:
                        axis.position = min(axis.travel, max(0.0, axis.position + way * axis.speed * dt))
                    for name, at in axis.switches.items():
                        near = axis.position >= at - 1e-6 if at > axis.travel / 2 else axis.position <= at + 1e-6
                        if near:
                            axis.position = at                  # a switch is at an end: the axis is there
                        self.set_input(eq, name, near)
                    continue
                fwd, bwd = self.output(eq, axis.forward), self.output(eq, axis.backward)
                direction = (1 if fwd else 0) - (1 if bwd else 0)
                if direction != axis.direction:
                    axis.direction, axis.on_since = direction, now if direction else None
                rate = 1.0
                if axis.speed:
                    speed = self.output(eq, axis.speed)
                    rate = 0.0 if speed is None else speed / axis.nominal
                if direction and now - axis.on_since >= axis.dead_s:
                    axis.position = min(1.0, max(0.0, axis.position + direction * rate * dt / axis.travel_s))
                for name, at in axis.switches.items():
                    self.set_input(eq, name, axis.position >= at if at >= 0.5 else axis.position <= at)
                if axis.readout:
                    self.set_input(eq, axis.readout["input"], axis.position * float(axis.readout["span"]))
            for eq, camera in self.cameras.items():
                for name in self.spec.equipment[eq].outputs:
                    camera.write(name, self.output(eq, name) or 0)
                camera.tick(now)
                for name in self.spec.equipment[eq].inputs:
                    self.set_input(eq, name, camera.read(name))
            for key, value in self.values.items():
                self.set_input(*key.split("."), value)


class SimServer(ModbusServer):
    """The simulator over Modbus TCP, its kinematics stepped every ``period`` s; use as a context manager."""

    def __init__(self, sim: ModuleSim, host="127.0.0.1", port=1502, period=0.01):
        super().__init__(sim, sim.step, host, port, period)
        self.sim = sim


def _serve(spec_path: str, host: str, port: int) -> None:
    with SimServer(ModuleSim(load(Path(spec_path))), host=host, port=port):
        threading.Event().wait()


@contextmanager
def separate(spec_path: Path | str, host="127.0.0.1", port=1502, timeout=15.0):
    """The simulator of a module in a process of its own, so that what the process using it does
    (a test that builds an AAS for seconds) cannot hold up the equipment it simulates."""
    process = multiprocessing.get_context("spawn").Process(target=_serve, args=(str(spec_path), host, port), daemon=True)
    process.start()
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                socket.create_connection(("127.0.0.1" if host == "0.0.0.0" else host, port), timeout=1).close()
                break
            except OSError:
                if not process.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError(f"the simulator of {spec_path} did not start on port {port}") from None
                time.sleep(0.1)
        yield process
    finally:
        process.terminate()
        process.join(5)


def main():
    """Run the simulator of one module from the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", help="Module specification (modules/*.yaml)")
    parser.add_argument("--port", type=int, help="Default: the spec's Modbus port")
    args = parser.parse_args()
    spec = load(Path(args.spec))
    sim = ModuleSim(spec)
    port = args.port or spec.modbus.port
    with SimServer(sim, port=port):
        print(f"{spec.module} simulator on 127.0.0.1:{port}; Ctrl+C to stop", flush=True)
        try:
            while True:
                time.sleep(1)
                axes = " ".join(f"{eq}={sim.position(eq):.2f}" for eq in sim.axes)
                print(f"{axes} on={sim.outputs_on()}", flush=True)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
