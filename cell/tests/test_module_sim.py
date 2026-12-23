"""The simulator's stepper as the PWM channel of a counted position (steps_per_unit): it counts the step
pulses, stops a run after its budget and moves the axis by its own steps per unit."""
from __future__ import annotations

from pathlib import Path
import sys

import yaml

CELL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CELL / "sim"))
from module_sim import ModuleSim  # noqa: E402
from modgen.spec import ModuleSpec  # noqa: E402


def counted(speed: float = 12.5) -> ModuleSim:
    """The filling module with its axis counted (160 steps per mm at 2 kHz); ``speed`` is the simulated
    axis's real one."""
    data = yaml.safe_load((CELL / "modules" / "filling.yaml").read_text(encoding="utf-8"))
    axis = data["equipment"]["LinearAxis"]
    axis["inputs"]["StepCount"] = {"type": "LREAL", "modbus": "i1"}
    axis["outputs"]["StepBudget"] = {"type": "LREAL", "modbus": "h1"}
    axis["position"].pop("speed")
    axis["position"].update(steps_per_unit=160.0, steps="StepCount", budget="StepBudget")
    axis["sim"]["stepper"].update(speed=speed, start=10.0)
    return ModuleSim(ModuleSpec.model_validate(data))


def run(sim: ModuleSim, budget: int, seconds: float, down: bool = True):
    """Write the budget, then the step output on (and Enable, Down), for ``seconds`` in steps of 10 ms."""
    sim.write_reg(1, budget)
    sim.write_bit(0, True)
    sim.write_bit(1, down)
    sim.write_reg(0, int(50 * 655.35))
    for _ in range(round(seconds / 0.01)):
        sim.step(0.01)


def count(sim: ModuleSim) -> int:
    return sim.read_regs("i", 1, 1)[0]


def test_a_run_stops_after_its_budget_and_its_steps_are_counted():
    sim = counted()
    run(sim, 1600, 2.0)                                  # 1600 steps take 0.8 s at 2 kHz
    assert count(sim) == 1600
    assert abs(sim.position("LinearAxis") - 20.0) < 1e-6  # 10 mm more
    sim.step(0.5)                                         # the output still on: the run stays stopped
    assert count(sim) == 1600
    sim.write_reg(0, 0)                                   # off, then a run without a budget, up
    sim.step(0.01)
    run(sim, 0, 0.5, down=False)
    assert count(sim) == 2600 and abs(sim.position("LinearAxis") - 13.75) < 1e-6
    sim.write_reg(0, 0)
    sim.step(0.1)
    assert count(sim) == 2600


def test_an_axis_whose_steps_per_unit_are_stated_wrongly_moves_by_its_own():
    sim = counted(speed=12.0)                            # really 166.7 steps per mm
    run(sim, 1600, 1.0)
    assert count(sim) == 1600 and abs(sim.position("LinearAxis") - 19.6) < 1e-6


def test_the_inspection_camera_answers_on_its_registers():
    """Trigger (c0) gives Done (d1) with the verdict (d2) and the image's number (i0); FailNext (c1) arms (d4)."""
    import time
    sim = ModuleSim(ModuleSpec.model_validate(yaml.safe_load((CELL / "modules" / "inspection.yaml").read_text(encoding="utf-8"))))
    assert sim.read_bits("d", 0, 5) == [True, False, False, False, False]
    for forced in (False, True):
        sim.write_bit(1, forced)
        sim.step(0.01)
        assert sim.read_bits("d", 4, 1) == [forced]
        sim.write_bit(0, True)
        ends = time.monotonic() + 3
        while not sim.read_bits("d", 1, 1)[0]:
            assert time.monotonic() < ends
            time.sleep(0.01)
            sim.step(0.01)
        assert sim.read_bits("d", 2, 2) == [not forced, forced]
        sim.write_bit(0, False)
        sim.step(0.01)
        assert sim.read_bits("d", 1, 1) == [False]
    assert sim.read_regs("i", 0, 1) == [2]
