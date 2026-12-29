"""The line's own 4diac program (lines/aseptic.yaml) controlling the whole line in simulation: every module's own program with
its simulator, the planar table, and no planner or agent. The tests are a client of the line's program only, and look at what
the modules and the shuttles do.

    python -m pytest cell/tests/test_line_live.py --module-forte-exe ../forte-runtime/fbe/build/modules-win/output/bin/forte.exe
"""
from pathlib import Path
import sys
import time

import pytest

from modgen.library import ERRORS as E, SKILL_STATES as S, STATES as M

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sim"))
from line_sim import LineSim, Recorder  # noqa: E402

START, RESULTS = "Skills/MakeBatch/Start", "Skills/MakeBatch/Results"
OUT = 0                                         # what a shuttle says of itself (Is)
FAST = 5.0                                      # the robots' jobs, that much quicker


@pytest.fixture
def line(request, tmp_path):
    exe = request.config.getoption("--module-forte-exe")
    if not exe:
        pytest.skip("Pass --module-forte-exe to run the line's program against FORTE")
    with LineSim(Path(exe), tmp_path, speed=FAST) as line:
        yield line


def until(what, timeout: float, period: float = 0.1):
    """Wait until ``what()`` is true."""
    deadline = time.monotonic() + timeout
    while not what():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(period)


def in_order(bars: list[dict]) -> dict[int, list[str]]:
    """Each unit's stations in the order it was at them; checks that no station had two units and no unit two stations at once."""
    for key in ("station", "unit", "shuttle"):
        for one in {b[key] for b in bars}:
            its = sorted((b for b in bars if b[key] == one), key=lambda b: b["start"])
            assert all(a["end"] <= z["start"] for a, z in zip(its, its[1:])), f"{key} {one} was in two places: {its}"
    return {u: [b["station"] for b in sorted((b for b in bars if b["unit"] == u), key=lambda b: b["start"])] for u in {b["unit"] for b in bars}}


def test_a_batch_goes_through_the_line(line):
    """Reset takes every module and shuttle, MakeBatch makes the units, several at a time and each in the order of the process;
    both stoppering modules work; Stop gives everything back."""
    line.ready()
    for name in line.spec.stations:
        assert line.of(name).value("Occupation/OccupiedBy") == "Line"
        assert line.ua.value(f"Stations/{name}/Able") is True
    recorder = Recorder(line)
    assert line.ua.call(START, line.me, 5, 1.5) == [True, 0, 5.0, 0.0, 0.0]
    time.sleep(0.3)
    changes, ways = recorder.stop(), in_order(recorder.bars())
    assert sorted(ways) == [1, 2, 3, 4, 5]
    for unit, way in ways.items():
        assert [w.rstrip("2") for w in way] == ["Loading", "Filling", "Stoppering", "Capping", "Inspection", "Unloading"], unit
    assert {"Stoppering", "Stoppering2"} <= {w for way in ways.values() for w in way}
    assert line.of("Filling").value("Skills/Filling/Parameters/Volume") == 1.5              # the batch's parameter
    assert line.of("Unloading").value("Skills/Unloading/Parameters/Slot") == 5.0            # the last unit's slot
    # Several units at a time, and nobody left on the way.
    bars = recorder.bars()
    assert any(a is not b and a["start"] < b["end"] and b["start"] < a["end"] for a in bars for b in bars)
    places = {line.ua.value(f"Shuttles/{i}/Where") for i in (1, 2, 3)}
    assert places == set(line.spec.table.parking)
    assert [v for _, p, v in changes if p == "Batch/Started"][-1] == 5.0
    # A second batch: the units' numbers go on.
    assert line.ua.call(START, line.me, 1, 1.0) == [True, 0, 1.0, 0.0, 0.0]
    assert line.of("Unloading").value("Skills/Unloading/Parameters/Slot") == 6.0
    assert line.ua.call(START, line.me, 0, 1.0)[:2] == [False, E["OutOfRange"]]
    assert line.ua.call(START, "somebody else", 1, 1.0)[:2] == [False, E["NotPermitted"]]
    assert line.ua.call("Module/Stop", line.me) == [True, 0]
    line.ua.expect("Module/State", M["Stopped"], timeout=60)
    for name in line.spec.stations:
        assert line.of(name).value("Occupation/OccupiedBy") == "" and line.of(name).value("Module/State") == M["Stopped"]


def test_a_module_lost_a_vial_rejected_and_the_module_returned(line):
    """Of two stoppering modules one is switched off: the line goes on with the other. A vial that does not pass goes to the
    reject. With no module for a step no batch is begun."""
    line.stations["Stoppering2"].stop()
    its = line.of("Inspection")
    for call in ("Occupation/Occupy", "Module/Reset"):
        assert its.call(call, "setup") == [True, 0]
    its.expect("Module/State", M["Idle"])
    assert its.call("Module/Start", "setup") == [True, 0]
    assert its.call("Skills/FailEvery/Start", "setup", 2)[:2] == [True, 0]                  # every second vial
    assert its.call("Module/Stop", "setup") == [True, 0]
    its.expect("Module/State", M["Stopped"])
    assert its.call("Occupation/Release", "setup") == [True, 0]
    line.ready(timeout=130)
    assert line.ua.value("Stations/Stoppering2/Able") is False and line.ua.value("Steps/Stopper/Stations") == 1
    recorder = Recorder(line)
    assert line.ua.call(START, line.me, 4, 1.0) == [True, 0, 2.0, 2.0, 0.0]
    time.sleep(0.3)
    recorder.stop()
    ways = in_order(recorder.bars())
    assert [way[-1] for _, way in sorted(ways.items())] == ["Unloading", "Rejecting", "Unloading", "Rejecting"]
    assert all("Stoppering" in way for way in ways.values())
    line.stations["Stoppering"].stop()
    until(lambda: line.ua.value("Steps/Stopper/Stations") == 0, 25)
    assert line.ua.call(START, line.me, 1, 1.0) == [True, E["NotReady"], 0.0, 0.0, 0.0]


def test_a_station_that_failed_waits_for_a_person(line):
    """A skill that fails: its unit goes to the reject, the station takes no more until somebody calls Return, the others go on."""
    line.ready()
    ua, press = line.ua, line.of("Stoppering")
    sim = line.stations["Stoppering"].sim
    axis, recorder = sim.axes["LinearAxis"], Recorder(line)
    run, speed = ua.start(START, line.me, 4, 1.0), axis.speed
    until(lambda: sim.position("LinearAxis") > 5.0, 90, 0.02)
    axis.speed = 0.0                                                                         # blocked on its way: it never gets home
    assert run.result(300) == [True, 0, 3.0, 1.0, 0.0]
    time.sleep(0.3)
    recorder.stop()
    ways = in_order(recorder.bars())
    assert sorted(way[-1] for way in ways.values()) == ["Rejecting", "Unloading", "Unloading", "Unloading"]
    assert ua.value("Stations/Stoppering/ErrorID") == E["Timeout"]
    assert ua.call("Stations/Stoppering/Return", "somebody else") == [False, E["NotPermitted"]]
    assert ua.call("Stations/Filling/Return", line.me) == [False, E["NotReady"]]              # nothing is wrong with it
    axis.speed = speed                                                                       # a person has put it right
    assert press.call("Skills/Home/Start", "Line") == [True, 0]
    assert ua.call("Stations/Stoppering/Return", line.me) == [True, 0]
    until(lambda: ua.value("Stations/Stoppering/Able") is True, 30)
    assert ua.call(START, line.me, 2, 1.0) == [True, 0, 2.0, 0.0, 0.0]


def test_a_step_cut_off_half_way_keeps_its_unit_where_it_is(line):
    """A skill aborted in the middle: the tool may still be in the unit, so its shuttle does not move until a person has looked
    after it, and the station comes back only after the shuttle. The others go on."""
    line.ready()
    ua, press = line.ua, line.of("Stoppering")
    recorder = Recorder(line)
    run = ua.start(START, line.me, 4, 1.0)
    press.expect("Skills/Stoppering/State", S["Running"], timeout=90)
    assert press.call("Skills/Stoppering/Abort", "Line") == [True, 0]                        # as a fault would end it
    accepted, error, good, rejected, lost = run.result(300)
    assert (accepted, error, good, rejected, lost) == (True, 0, 3.0, 0.0, 1.0)
    time.sleep(0.3)
    recorder.stop()
    ways = in_order(recorder.bars())
    assert sorted(way[-1] for way in ways.values()) == ["Stoppering", "Unloading", "Unloading", "Unloading"]
    kept, = [i for i in (1, 2, 3) if ua.value(f"Shuttles/{i}/Is") == OUT]
    assert ua.value(f"Shuttles/{kept}/Where") == "Stoppering" and ua.value("Stations/Stoppering/ErrorID") == E["Interrupted"]
    assert ua.call("Stations/Stoppering/Return", line.me) == [False, E["NotReady"]]           # the shuttle still stands there
    assert ua.call(f"Shuttles/{kept}/Return", line.me) == [True, 0]
    until(lambda: ua.value(f"Shuttles/{kept}/Is") != OUT, 15)
    assert ua.call("Stations/Stoppering/Return", line.me) == [True, 0]
    until(lambda: ua.value("Stations/Stoppering/Able") is True, 30)
    assert ua.call(START, line.me, 2, 1.0) == [True, 0, 2.0, 0.0, 0.0]


def test_stop_lets_the_units_under_way_end_and_abort_does_not(line):
    """Stop: no new units, those begun are finished. Abort: everything stands still at once; a shuttle that had a unit on it takes
    part again only when a person has looked after it."""
    line.ready()
    ua = line.ua
    run = ua.start(START, line.me, 20, 1.0)
    until(lambda: ua.value("Batch/Started") >= 2, 60)
    assert ua.call("Module/Stop", line.me) == [True, 0]
    accepted, error, good, rejected, lost = run.result(300)
    assert (accepted, error) == (True, E["Interrupted"]) and good == ua.value("Batch/Started") < 20 and rejected == lost == 0
    ua.expect("Module/State", M["Stopped"], timeout=60)

    line.ready()
    run = ua.start(START, line.me, 20, 1.0)
    until(lambda: ua.value("Stations/Filling/Phase") == 1, 60)
    assert ua.call("Module/Abort", line.me) == [True, 0]
    assert run.result(10)[:2] == [True, E["Interrupted"]]
    for name in line.spec.stations:
        line.of(name).expect("Module/State", M["Aborted"], timeout=5)
    out = [i for i in (1, 2, 3) if ua.value(f"Shuttles/{i}/Unit") > good]                  # those that had a unit of this batch
    assert out
    assert ua.call("Module/Clear", line.me) == [True, 0]
    until(lambda: line.of("Filling").value("Occupation/OccupiedBy") == "", 10)
    line.ready()
    until(lambda: all((ua.value(f"Shuttles/{i}/Is") == OUT) == (i in out) for i in (1, 2, 3)), 10)
    for i in out:
        assert ua.call(f"Shuttles/{i}/Return", line.me) == [True, 0]
    until(lambda: all(ua.value(f"Shuttles/{i}/Is") != OUT for i in (1, 2, 3)), 15)
    assert ua.call(START, line.me, 2, 1.0) == [True, 0, 2.0, 0.0, 0.0]
