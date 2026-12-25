"""The filling and stoppering modules against FORTE and the module simulator: module states, every
skill, the IO they drive, and what happens on stop, abort and a fault. All over OPC UA.

    python -m pytest cell/tests/test_filling_stoppering_live.py --module-forte-exe runtime/fbe/build/modules-win/output/bin/forte.exe

Also with --pi-host and --sim-host, as cell/tests/test_module_live.py.
"""
import time
import uuid

import pytest

from test_module_live import DONE, E, M, S, outputs, ready, running

# Filling's parameter after the Volume: InsertPosition (the needle 40 mm down, the planner's 100 - 30 - 35 + 5).
PLACE = (40.0,)


def in_order(history, *values, timeout=1.0) -> bool:
    """``values`` appear in the recorded ``history`` in this order (other values may lie between);
    waits a moment for the last notifications of the subscription."""
    deadline = time.monotonic() + timeout
    while True:
        it = iter(list(history))
        if all(v in it for v in values):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


def on_time(sim, name) -> float:
    """Seconds the BOOL output ``name`` was on, the last time it was switched on and off."""
    edges = [(t, v) for t, n, v in sim.trace if n == name]
    on = max(i for i, (_, v) in enumerate(edges) if v)
    return edges[on + 1][0] - edges[on][0]


def settled(sim, wait=0.3):
    """The outputs that are on after the equipment had time to switch off."""
    time.sleep(wait)
    return sim.outputs_on()


# --------------------------------------------------------------------------------------------
# Module states (both modules)
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["filling", "stoppering"])
def test_module_states_follow_the_commands_of_its_occupant(request, tmp_path, name):
    with running(request, tmp_path, name) as (sim, ua):
        a, b = str(uuid.uuid4()), str(uuid.uuid4())

        def refused(error, *commands, session=a):
            for command in commands:
                assert ua.call(f"Module/{command}", session) == [False, error], command

        refused(E["NotPermitted"], "Reset", "Abort")                        # nobody occupies the module
        assert ua.call("Occupation/Occupy", a) == [True, 0]
        refused(E["NotReady"], "Start", "Stop", "Clear")                    # Stopped
        assert ua.call("Module/Reset", a) == [True, 0]
        ua.expect("Module/State", M["Idle"], timeout=15)
        refused(E["NotReady"], "Reset", "Clear")                            # Idle
        assert ua.call("Module/Start", a) == [True, 0]
        ua.expect("Module/State", M["Execute"])
        refused(E["NotReady"], "Reset", "Start", "Clear")                   # Execute
        refused(E["NotPermitted"], "Stop", "Abort", session=b)              # not the occupant
        assert ua.call("Module/Stop", a) == [True, 0]
        ua.expect("Module/State", M["Stopped"], timeout=10)
        assert ua.call("Module/Reset", a) == [True, 0]
        ua.expect("Module/State", M["Idle"], timeout=15)
        assert ua.call("Module/Start", a) == [True, 0]
        ua.expect("Module/State", M["Execute"])
        assert ua.call("Module/Abort", a) == [True, 0]
        ua.expect("Module/State", M["Aborted"])
        refused(E["NotReady"], "Reset", "Start", "Stop", "Abort")           # Aborted
        assert settled(sim) == []
        assert ua.call("Module/Clear", a) == [True, 0]
        ua.expect("Module/State", M["Stopped"])
        assert sim.shoot_through == 0


# --------------------------------------------------------------------------------------------
# Filling module
# --------------------------------------------------------------------------------------------

@pytest.fixture
def filling(request, tmp_path):
    with running(request, tmp_path, "filling", getattr(request, "param", None)) as (sim, ua):
        yield sim, ua


AXIS = "Equipment/LinearAxis"


def at(sim, ua, position, tolerance=1.5):
    """The axis says it is at ``position``, and the simulated one is there too (it is not measured:
    the difference is what starting and stopping late costs at 12.5 mm/s)."""
    return (ua.value(f"{AXIS}/ActualPosition") == pytest.approx(position, abs=0.001)
            and sim.position("LinearAxis") == pytest.approx(position, abs=tolerance))


def test_filling_resetting_finds_home_and_stopping_returns_there(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    assert sim.position("LinearAxis") == 15.0                                # left somewhere in between
    ua.expect(f"{AXIS}/AtHome", False)
    assert ua.value(f"{AXIS}/Homed") is False                                # the controller does not know where
    states = ua.record("Module/State")
    assert ua.call("Occupation/Occupy", a) == [True, 0]
    assert ua.call("Module/Reset", a) == [True, 0]
    ua.expect("Module/State", M["Idle"], timeout=10)
    assert ua.value(f"{AXIS}/AtHome") is True and ua.value(f"{AXIS}/Homed") is True
    assert ua.value(f"{AXIS}/ActualPosition") == 0.0 and sim.position("LinearAxis") == 0.0
    assert ua.value("Procedures/Resetting/Home/State") in DONE
    assert ua.value("Procedures/Resetting/Tare/State") in DONE               # the scale is tared with it
    assert ua.call("Module/Start", a) == [True, 0]
    assert ua.call("Skills/MoveAxis/Start", a, 30.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert at(sim, ua, 30.0)
    assert ua.call("Module/Stop", a) == [True, 0]                            # the Stopping procedure homes it
    ua.expect("Module/State", M["Stopped"], timeout=8)
    assert ua.value(f"{AXIS}/AtHome") is True and sim.position("LinearAxis") == 0.0
    assert in_order(states, M["Resetting"], M["Idle"], M["Execute"], M["Stopping"], M["Stopped"]), states
    assert settled(sim) == []


def test_filling_the_axis_moves_to_a_position_from_either_side(filling):
    """A stepper with a limit switch: the controller knows the position from the time it has stepped."""
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    # Already there: succeeds without driving.
    assert ua.call("Skills/MoveAxis/Start", a, 0.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"])
    assert outputs(sim) == []
    assert ua.call("Skills/MoveAxis/Start", a, 80.0) == [False, E["OutOfRange"]]       # beyond its travel
    # Down to 40 mm: enabled, direction down, stepping; then everything off.
    states, moving = ua.record("Skills/MoveAxis/State"), ua.record(f"{AXIS}/Moving")
    started = time.monotonic()
    assert ua.call("Skills/MoveAxis/Start", a, 40.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert 2.9 <= time.monotonic() - started <= 4.2                          # 40 mm at 12.5 mm/s
    assert in_order(states, S["Running"], S["Succeeded"]) and in_order(moving, True, False)
    assert at(sim, ua, 40.0)
    assert ua.value("Skills/MoveAxis/Parameters/Position") == 40.0
    assert outputs(sim, "LinearAxis.Down") == [("LinearAxis.Down", True), ("LinearAxis.Down", False)]
    assert [v for n, v in outputs(sim, "LinearAxis.Step")] == [50.0, None]
    assert settled(sim) == []
    # Back up to 10 mm: the same skill, the other direction.
    sim.trace.clear()
    assert ua.call("Skills/MoveAxis/Start", a, 10.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert at(sim, ua, 10.0)
    assert outputs(sim, "LinearAxis.Down") == [] and [v for n, v in outputs(sim, "LinearAxis.Step")] == [50.0, None]
    # While it moves, the position on the way is published.
    seen = ua.record(f"{AXIS}/ActualPosition")
    assert ua.call("Skills/MoveAxis/Start", a, 50.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    between = [v for v in seen if 10.0 < v < 50.0]
    assert len(between) >= 3 and between == sorted(between), seen
    assert settled(sim) == []


def test_filling_a_move_cut_short_leaves_the_axis_where_the_time_puts_it(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    run = ua.start("Skills/MoveAxis/Start", a, 50.0)
    ua.expect("Skills/MoveAxis/State", S["Running"], timeout=1)
    time.sleep(1.0)
    assert ua.call("Skills/MoveAxis/Stop", a) == [True, 0]
    assert run.result(timeout=3) == [True, E["Interrupted"]]                 # Start answers how the run ended
    ua.expect("Skills/MoveAxis/State", S["Failed"], timeout=3)
    assert ua.value("Skills/MoveAxis/ErrorID") == E["Interrupted"]
    assert settled(sim) == []
    stopped = sim.position("LinearAxis")
    assert 12.0 < stopped < 35.0
    ua.expect(f"{AXIS}/Moving", False)
    assert ua.value(f"{AXIS}/ActualPosition") == pytest.approx(stopped, abs=2.0)        # by time, not measured
    assert ua.value(f"{AXIS}/Homed") is True
    # From there on to a position, as from any other.
    assert ua.call("Skills/MoveAxis/Start", a, 5.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert at(sim, ua, 5.0, tolerance=3.0)


def test_filling_an_axis_that_lost_its_reference_has_to_home_first(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    assert ua.call("Skills/MoveAxis/Start", a, 40.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    # Homing cut short: it was driven without counting, so where it is is no longer known.
    run = ua.start("Skills/Home/Start", a)
    ua.expect("Skills/Home/State", S["Running"], timeout=1)
    time.sleep(0.5)
    assert ua.call("Skills/Home/Stop", a) == [True, 0]
    assert run.result(timeout=3) == [True, E["Interrupted"]]
    ua.expect("Skills/Home/State", S["Failed"], timeout=3)
    ua.expect(f"{AXIS}/Homed", False)
    assert ua.call("Skills/MoveAxis/Start", a, 10.0) == [True, E["PreconditionViolated"]]
    assert ua.value("Skills/MoveAxis/State") == S["Failed"]
    assert ua.value("Skills/MoveAxis/ErrorID") == E["PreconditionViolated"]
    assert settled(sim) == [] and sim.position("LinearAxis") > 20.0          # it did not move
    assert ua.call("Skills/Home/Start", a) == [True, 0]
    ua.expect("Skills/Home/State", S["Succeeded"], timeout=10)
    assert ua.value(f"{AXIS}/Homed") is True and ua.value(f"{AXIS}/ActualPosition") == 0.0
    assert ua.call("Skills/MoveAxis/Start", a, 10.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert at(sim, ua, 10.0)


def test_a_skill_shows_succeeded_for_a_moment_then_is_idle_again(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    states = ua.record("Skills/Weigh/State")
    assert ua.call("Skills/Weigh/Start", a)[:2] == [True, 0]                # answered as it succeeds
    ua.expect("Skills/Weigh/State", S["Succeeded"], timeout=2)
    succeeded = time.monotonic()
    ua.expect("Skills/Weigh/State", S["Idle"], timeout=3)
    assert 1.2 <= time.monotonic() - succeeded <= 2.2                        # Succeeded for 1.5 s
    assert in_order(states, S["Running"], S["Succeeded"], S["Idle"]), states
    assert ua.value("Skills/Weigh/ErrorID") == 0
    # Started again while it shows Succeeded: the earlier success no longer sends it to Idle.
    assert ua.call("Skills/Tare/Start", a) == [True, 0]
    ua.expect("Skills/Tare/State", S["Succeeded"], timeout=4)
    run = ua.start("Skills/Tare/Start", a)                                   # tares for 2 s
    ua.expect("Skills/Tare/State", S["Running"], timeout=1)
    time.sleep(1.7)                                                          # past the first success's 1.5 s
    assert ua.value("Skills/Tare/State") == S["Running"]
    assert run.result(timeout=2) == [True, 0]
    ua.expect("Skills/Tare/State", S["Succeeded"], timeout=2)
    ua.expect("Skills/Tare/State", S["Idle"], timeout=3)
    # A failure stays until the next start.
    run = ua.start("Skills/MoveAxis/Start", a, 50.0)
    ua.expect("Skills/MoveAxis/State", S["Running"], timeout=1)
    assert ua.call("Skills/MoveAxis/Stop", a) == [True, 0]
    assert run.result(timeout=3) == [True, E["Interrupted"]]
    ua.expect("Skills/MoveAxis/State", S["Failed"], timeout=3)
    time.sleep(2.0)
    assert ua.value("Skills/MoveAxis/State") == S["Failed"]


def test_filling_scale_skills(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    started = time.monotonic()
    run = ua.start("Skills/Tare/Start", a)
    ua.expect("Skills/Tare/State", S["Running"], timeout=1)
    assert ua.call("Skills/Weigh/Start", a)[:2] == [False, E["Busy"]]        # the scale is taken (no result)
    assert run.result(timeout=4) == [True, 0]
    assert 1.8 <= time.monotonic() - started <= 3.0                          # tares for 2 s
    sim.values["Scale.Weight"] = 3.25
    assert ua.call("Skills/Weigh/Start", a) == [True, 0, pytest.approx(3.25)]   # the answer carries the weight
    assert ua.value("Skills/Weigh/State") == S["Succeeded"]
    assert ua.value("Skills/Weigh/Results/Weight") == pytest.approx(3.25)
    assert ua.value("Equipment/Scale/Weight") == pytest.approx(3.25)
    assert outputs(sim) == []                                                # the scale has no outputs


def test_filling_the_pump_dispenses_on_its_own_and_for_the_volume(filling):
    """Dispensing is a skill like any other. No pump is wired yet: the volume is a time at the flow rate."""
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    assert ua.call("Skills/Dispensing/Start", a, 20.0, 1.0) == [False, E["OutOfRange"]]
    started = time.monotonic()
    run = ua.start("Skills/Dispensing/Start", a, 3.0, 2.0)                    # 3 mL at 2 mL/s
    ua.expect("Skills/Dispensing/State", S["Running"], timeout=1)
    meanwhile = ua.start("Skills/Filling/Start", a, 1.0, *PLACE)         # its needle goes down meanwhile
    assert run.result(timeout=4) == [True, 0]
    assert 1.2 <= time.monotonic() - started <= 2.2
    assert (ua.value("Skills/Dispensing/Parameters/Volume"), ua.value("Skills/Dispensing/Parameters/FlowRate")) == (3.0, 2.0)
    assert meanwhile.result(timeout=30)[:2] == [True, 0]
    assert outputs(sim, "LinearAxis.Step") != []                             # only the needle moved meanwhile


def test_filling_the_volume_decides_how_long_it_dispenses(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    assert ua.call("Skills/Filling/Start", a, 20.0, *PLACE)[:2] == [False, E["OutOfRange"]]   # offers 0.5 to 10 mL
    assert ua.call("Skills/Filling/Start", a, 0.1, *PLACE)[:2] == [False, E["OutOfRange"]]
    took = {}
    for volume in (1.0, 2.5):
        run = ua.start("Skills/Filling/Start", a, volume, *PLACE)
        ua.expect("Skills/Filling/Execute/Dispensing/State", S["Running"], timeout=6)
        started = time.monotonic()
        assert ua.value("Skills/Filling/Parameters/Volume") == volume
        assert ua.value("Skills/Filling/Execute/Dispensing/Parameters/Volume") == volume
        ua.expect("Skills/Filling/Execute/Home/State", S["Running"], timeout=6)
        took[volume] = time.monotonic() - started
        assert run.result(timeout=8)[:2] == [True, 0]
        ua.expect("Skills/Filling/State", S["Succeeded"], timeout=8)
    assert 0.7 <= took[1.0] <= 1.5 and 2.2 <= took[2.5] <= 3.0, took
    assert settled(sim) == []


def test_filling_dispensing_runs_its_steps_in_order_and_holds_the_needle(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    steps = {s: ua.record(f"Skills/Filling/Execute/{s}/State") for s in ["NeedleDown", "Dispensing", "Home", "Weigh"]}
    run = ua.start("Skills/Filling/Start", a, 1.0, *PLACE)
    ua.expect("Skills/Filling/Execute/Dispensing/State", S["Running"], timeout=6)
    assert at(sim, ua, 40.0)                                                # dispensing at the filling position
    assert ua.value("Skills/Filling/Execute/NeedleDown/Parameters/Position") == 40.0
    assert ua.value("Skills/Filling/Execute/NeedleDown/State") in DONE
    assert ua.value("Skills/Filling/Execute/Home/State") == S["Idle"]
    assert ua.call("Skills/MoveAxis/Start", a, 0.0) == [False, E["Busy"]]   # Filling holds the needle
    assert run.result(timeout=8) == [True, 0, pytest.approx(2.0)]                       # FillWeight
    ua.expect("Skills/Filling/State", S["Succeeded"], timeout=8)
    assert all(in_order(h, S["Running"], S["Succeeded"]) for h in steps.values()), steps
    assert ua.value("Skills/Filling/Results/FillWeight") == pytest.approx(2.0)
    assert at(sim, ua, 0.0)
    assert ua.value("Module/State") == M["Execute"]                         # the module stays in Execute
    # The needle is free again, and the skill runs a second time.
    assert ua.call("Skills/Filling/Start", a, 1.0, *PLACE)[:2] == [True, 0]
    assert ua.value("Skills/Filling/State") == S["Succeeded"]
    assert settled(sim) == []


def test_filling_stop_of_dispensing_homes_the_needle(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    states = ua.record("Skills/Filling/State")
    run = ua.start("Skills/Filling/Start", a, 1.0, *PLACE)
    ua.expect("Skills/Filling/Execute/Dispensing/State", S["Running"], timeout=6)
    assert ua.call("Skills/Filling/Stop", a) == [True, 0]
    assert run.result(timeout=6)[:2] == [True, E["Interrupted"]]
    ua.expect("Skills/Filling/State", S["Failed"], timeout=6)
    assert ua.value("Skills/Filling/ErrorID") == E["Interrupted"]
    assert in_order(states, S["Running"], S["Stopping"], S["Failed"]), states
    assert ua.value("Skills/Filling/Execute/Dispensing/ErrorID") == E["Interrupted"]
    assert ua.value("Skills/Filling/Stopping/Home/State") in DONE
    assert ua.value(f"{AXIS}/AtHome") is True and sim.position("LinearAxis") == 0.0
    assert ua.value("Module/State") == M["Execute"]
    assert ua.call("Skills/MoveAxis/Start", a, 20.0) == [True, 0]           # the needle was released
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert at(sim, ua, 20.0)


def test_filling_abort_switches_off_and_the_module_recovers(filling):
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    run = ua.start("Skills/Filling/Start", a, 1.0, *PLACE)
    ua.expect("Skills/Filling/Execute/NeedleDown/State", S["Running"], timeout=6)   # after the tare
    time.sleep(0.8)                                                          # the needle is on its way down
    assert sim.outputs_on() != []
    assert ua.call("Module/Abort", a) == [True, 0]
    assert run.result(timeout=3)[:2] == [True, E["Interrupted"]]
    ua.expect("Module/State", M["Aborted"])
    ua.expect("Skills/Filling/State", S["Aborted"])
    ua.expect("Skills/Filling/Execute/NeedleDown/State", S["Aborted"])
    assert settled(sim) == []
    stopped = sim.position("LinearAxis")
    assert 5.0 < stopped < 35.0                                              # stopped where it was
    ua.expect(f"{AXIS}/Moving", False)
    assert ua.value(f"{AXIS}/ActualPosition") == pytest.approx(stopped, abs=2.0)
    assert ua.call("Skills/Filling/Start", a, 1.0, *PLACE)[:2] == [False, E["NotReady"]]
    # Clear, reset (the needle goes home) and run again.
    assert ua.call("Module/Clear", a) == [True, 0]
    ua.expect("Module/State", M["Stopped"])
    ua.expect("Skills/Filling/State", S["Idle"])
    assert ua.call("Module/Reset", a) == [True, 0]
    ua.expect("Module/State", M["Idle"], timeout=10)
    assert ua.value(f"{AXIS}/AtHome") is True
    assert ua.call("Module/Start", a) == [True, 0]
    ua.expect("Module/State", M["Execute"])
    assert ua.call("Skills/Filling/Start", a, 1.0, *PLACE)[:2] == [True, 0]
    assert ua.value("Skills/Filling/State") == S["Succeeded"]


@pytest.mark.parametrize("filling", [{"Home.Timeout": "T#3s"}], indirect=True)
def test_filling_an_axis_that_never_reaches_its_switch_fails_homing_and_is_freed(filling):
    """Only the limit switch is a sensor: a blocked axis shows when it is to find it. A move to a
    position is not measured, so a blocked axis is not noticed there."""
    sim, ua = filling
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    assert ua.call("Skills/MoveAxis/Start", a, 30.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    sim.axes["LinearAxis"].speed = 0.0                                       # blocked
    assert ua.call("Skills/Home/Start", a) == [True, E["Timeout"]]
    assert ua.value("Skills/Home/State") == S["Failed"]
    assert ua.value("Skills/Home/ErrorID") == E["Timeout"]
    assert settled(sim) == [] and ua.value(f"{AXIS}/Homed") is False
    assert ua.value("Module/State") == M["Execute"]
    sim.axes["LinearAxis"].speed = 20.0
    assert ua.call("Skills/Home/Start", a) == [True, 0]                      # free again
    ua.expect("Skills/Home/State", S["Succeeded"], timeout=10)
    assert ua.value(f"{AXIS}/Homed") is True


# --------------------------------------------------------------------------------------------
# Stoppering module
# --------------------------------------------------------------------------------------------

@pytest.fixture
def stoppering(request, tmp_path):
    with running(request, tmp_path, "stoppering", getattr(request, "param", None)) as (sim, ua):
        yield sim, ua


HELD = ["Arm.Angle"]              # the servo arm keeps its angle, and so its pulses, once the module was reset


def turns(sim) -> list[int]:
    """The angles the arm was turned to, in order."""
    return [round(v) for _, v in outputs(sim, "Arm.Angle") if v is not None]


def test_stoppering_resetting_homes_the_head_and_then_turns_the_arm_back(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    assert ua.call("Occupation/Occupy", a) == [True, 0]
    assert ua.call("Module/Reset", a) == [True, 0]
    ua.expect("Module/State", M["Idle"], timeout=12)
    assert sim.position("LinearAxis") == 0.0
    assert ua.value("Equipment/LinearAxis/AtHome") is True and ua.value("Equipment/LinearAxis/Homed") is True
    assert ua.value("Procedures/Resetting/Home/State") in DONE
    assert ua.value("Procedures/Resetting/ArmBack/State") in DONE
    # The head is up before the arm turns.
    assert turns(sim) == [0]
    first, last = (next(t for t, n, v in sim.trace if n == "Arm.Angle"), max(t for t, n, v in sim.trace if n == "LinearAxis.Step"))
    assert last <= first
    assert settled(sim) == HELD


def test_stoppering_has_the_same_axis_skills_as_the_filling_module(stoppering):
    """One kind of component, the same two skills in every module that has one."""
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    assert ua.call("Skills/MoveAxis/Start", a, 80.0) == [False, E["OutOfRange"]]
    assert ua.call("Skills/MoveAxis/Start", a, 25.0) == [True, 0]
    ua.expect("Skills/MoveAxis/State", S["Succeeded"], timeout=10)
    assert ua.value("Equipment/LinearAxis/ActualPosition") == 25.0
    assert sim.position("LinearAxis") == pytest.approx(25.0, abs=1.5)
    assert ua.call("Skills/Home/Start", a) == [True, 0]
    ua.expect("Skills/Home/State", S["Succeeded"], timeout=10)
    assert ua.value("Equipment/LinearAxis/AtHome") is True and sim.position("LinearAxis") == 0.0
    assert settled(sim) == HELD


def test_stoppering_the_arm_takes_a_stopper_out_and_back(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    states = ua.record("Skills/LoadStopper/State")
    started = time.monotonic()
    assert ua.call("Skills/LoadStopper/Start", a) == [True, 0]
    assert 4.8 <= time.monotonic() - started <= 6.5                          # 2.5 s each way, by time
    assert ua.value("Skills/LoadStopper/State") == S["Succeeded"]
    assert in_order(states, S["Running"], S["Succeeded"]), states
    assert turns(sim) == [180, 0]
    out, back = (t for t, _, _ in [e for e in sim.trace if e[1] == "Arm.Angle"])
    assert 2.2 <= back - out <= 2.9
    assert outputs(sim, "LinearAxis.Step") == [] and settled(sim) == HELD


def test_stoppering_an_arm_that_is_stopped_turns_back(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    run = ua.start("Skills/LoadStopper/Start", a)
    ua.expect("Skills/LoadStopper/State", S["Running"], timeout=1)
    time.sleep(1.0)
    assert turns(sim) == [180]
    assert ua.call("Skills/LoadStopper/Stop", a) == [True, 0]
    assert run.result(timeout=6) == [True, E["Interrupted"]]
    ua.expect("Skills/LoadStopper/State", S["Failed"], timeout=6)
    assert ua.value("Skills/LoadStopper/ErrorID") == E["Interrupted"]
    assert turns(sim) == [180, 0] and settled(sim) == HELD


def test_stoppering_runs_its_steps_in_order_and_holds_its_equipment(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    steps = {s: ua.record(f"Skills/Stoppering/Execute/{s}/State") for s in ["LoadStopper", "Approach", "InsertStopper", "Home"]}
    positions = ua.record("Equipment/LinearAxis/ActualPosition")
    run = ua.start("Skills/Stoppering/Start", a)
    ua.expect("Skills/Stoppering/Execute/Approach/State", S["Running"], timeout=8)
    assert turns(sim) == [180, 0]                                            # the stopper is there, the arm out of the way
    # Stoppering holds what its steps have used so far, to its end: the arm and the head.
    assert ua.call("Skills/LoadStopper/Start", a) == [False, E["Busy"]]
    assert ua.call("Skills/MoveAxis/Start", a, 0.0) == [False, E["Busy"]]
    assert run.result(timeout=20) == [True, 0]
    assert ua.value("Skills/Stoppering/State") == S["Succeeded"]
    assert all(in_order(h, S["Running"], S["Succeeded"]) for h in steps.values()), steps
    # Approach, press, home. The head is at 40 only until the next step moves it on, some milliseconds: a
    # subscription may miss that value, so the approach is read from its step (which succeeded).
    assert ua.value("Skills/Stoppering/Execute/Approach/Parameters/Position") == 40.0
    assert in_order(positions, 50.0, 0.0) and any(0.0 < p <= 40.0 for p in positions), positions
    assert ua.value("Module/State") == M["Execute"]
    assert settled(sim) == []                                                # released: the arm, back already, without pulses


def test_stoppering_stop_homes_the_head(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    states = ua.record("Skills/Stoppering/State")
    run = ua.start("Skills/Stoppering/Start", a)
    ua.expect("Skills/Stoppering/Execute/Approach/State", S["Running"], timeout=10)
    time.sleep(1.0)
    assert ua.call("Skills/Stoppering/Stop", a) == [True, 0]
    assert run.result(timeout=12) == [True, E["Interrupted"]]
    ua.expect("Skills/Stoppering/State", S["Failed"], timeout=12)
    assert ua.value("Skills/Stoppering/ErrorID") == E["Interrupted"]
    assert in_order(states, S["Running"], S["Stopping"], S["Failed"]), states
    assert ua.value("Skills/Stoppering/Stopping/Home/State") in DONE
    assert sim.position("LinearAxis") == 0.0 and settled(sim) == []          # the arm, back already, without pulses


def test_stoppering_abort_switches_off_and_the_module_recovers(stoppering):
    sim, ua = stoppering
    a = str(uuid.uuid4())
    ready(sim, ua, a)
    run = ua.start("Skills/Stoppering/Start", a)
    ua.expect("Skills/Stoppering/Execute/Approach/State", S["Running"], timeout=10)
    time.sleep(1.0)
    assert ua.call("Module/Abort", a) == [True, 0]
    assert run.result(timeout=3) == [True, E["Interrupted"]]
    ua.expect("Module/State", M["Aborted"])
    ua.expect("Skills/Stoppering/State", S["Aborted"])
    assert settled(sim) == []                                                # the arm's pulses too
    assert 5.0 < sim.position("LinearAxis") < 35.0                           # left where it was
    assert ua.call("Module/Clear", a) == [True, 0]
    ua.expect("Module/State", M["Stopped"])
    assert ua.call("Module/Reset", a) == [True, 0]                           # the head home, then the arm back
    ua.expect("Module/State", M["Idle"], timeout=12)
    assert sim.position("LinearAxis") == 0.0
    assert ua.call("Module/Start", a) == [True, 0]
    ua.expect("Module/State", M["Execute"])
    assert ua.call("Skills/Stoppering/Start", a) == [True, 0]
    assert ua.value("Skills/Stoppering/State") == S["Succeeded"]
