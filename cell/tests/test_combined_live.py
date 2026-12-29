"""One software module out of two physical ones (modules/combined/fill-stop.yaml), on three FORTEs: the filling
and the stoppering module with their simulators, as they run in the lab, and the combined module that commands
them over OPC UA. The test is a client of the combined module only, and looks at what the members do.

    python -m pytest cell/tests/test_combined_live.py --module-forte-exe ../forte-runtime/fbe/build/modules-win/output/bin/forte.exe
"""
from contextlib import ExitStack
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from conftest import free_port, launch_forte
from iec61499_mgmt.bootfile import deployment
from iec61499_mgmt.protocol import Client
from iec61499_mgmt.sysfile import load_application
from modgen import load, read_spec, spec_file, system_file
from modgen.spec import ModuleSpec
from modsync.compare import Candidate
from modsync.sync import inspect, push
from test_module_live import E, M, ModuleUa, S, running

ME = "a client of the combined module"
PLACE = 40.0                     # the needle's InsertPosition


def ua_port(ua) -> int:
    return ua.client.aio_obj.server_url.port


@pytest.fixture
def line(request, tmp_path):
    """The members (``filler``, ``press``: their simulator and OPC UA client) and the combined module (``ua``)."""
    if request.config.getoption("--pi-host"):
        pytest.skip("three FORTEs on this machine")
    spec = load(spec_file("fill-stop"))
    with ExitStack() as stack:
        members, off = {}, {}
        for name, member in (("Filler", "filling"), ("StopperPress", "stoppering")):
            (folder := tmp_path / member).mkdir()
            own = ExitStack()                       # each can be switched off on its own
            stack.callback(own.close)
            sim, ua = own.enter_context(running(request, folder, member))
            members[name], off[name] = SimpleNamespace(sim=sim, ua=ua), own.close
        app = load_application(system_file(spec.project), spec.module)
        at = {spec.members[n].endpoints["pc"]: f"opc.tcp://127.0.0.1:{ua_port(m.ua)}" for n, m in members.items()}
        ends = {k: f'"{at[v.strip(chr(34))]}"' for k, v in app.parameters.items() if k.endswith(".Endpoint")}
        assert len(ends) == 6                       # each member, each skill, each step
        port, forte = free_port(), Path(request.config.getoption("--module-forte-exe")).resolve(strict=True)
        (folder := tmp_path / "combined").mkdir()
        with launch_forte(forte, folder, None, ["-op", str(port)]) as management, Client("127.0.0.1", management) as client:
            for command in deployment(app, overrides=ends, container=spec.module):
                client.execute(command)
            ua = ModuleUa(port, spec.module)
            try:
                ua.expect("Module/State", M["Stopped"])
                for name in members:
                    ua.expect(f"Members/{name}/Connected", True, timeout=15)
                yield SimpleNamespace(ua=ua, filler=members["Filler"], press=members["StopperPress"], off=off,
                                      client=client, port=management, at=at)
            finally:
                ua.close()


def taken(line):
    """The combined module in Execute, and so its members."""
    assert line.ua.call("Occupation/Occupy", ME) == [True, 0]
    assert line.ua.call("Module/Reset", ME) == [True, 0]
    line.ua.expect("Module/State", M["Idle"], timeout=40)
    assert line.ua.call("Module/Start", ME) == [True, 0]
    line.ua.expect("Module/State", M["Execute"])


def test_it_fills_one_vial_while_another_gets_its_stopper(line):
    """Reset takes both members and homes them, one Start runs a skill at each at the same time and answers with the
    result of one, Stop gives them back stopped and free."""
    ua, members = line.ua, (line.filler, line.press)
    taken(line)
    for member, name in zip(members, ("Filler", "StopperPress")):
        assert member.ua.value("Occupation/OccupiedBy") == "FillStop"
        assert member.ua.value("Module/State") == M["Execute"]
        assert ua.value(f"Members/{name}/Ready") is True
    filling, stoppering = line.filler.ua.record("Skills/Filling/State"), line.press.ua.record("Skills/Stoppering/State")
    began = time.monotonic()
    run = ua.start("Skills/FillAndStopper/Start", ME, 1.5, PLACE)
    line.filler.ua.expect("Skills/Filling/State", S["Running"])
    line.press.ua.expect("Skills/Stoppering/State", S["Running"])             # at the same time
    accepted, error, weight = run.result(60)
    took = time.monotonic() - began
    assert (accepted, error) == (True, 0) and weight == pytest.approx(line.filler.ua.value("Skills/Filling/Results/FillWeight"))
    assert weight > 0.5 and ua.value("Skills/FillAndStopper/Results/FillWeight") == weight
    assert line.filler.ua.value("Skills/Filling/Parameters/Volume") == 1.5
    assert took > 5                                   # longer than FORTE's client waits for an answer
    for states in (filling, stoppering):
        assert [s for s in states if s in (S["Running"], S["Succeeded"], S["Failed"])] == [S["Running"], S["Succeeded"]]
    # One member's skill on its own: the first and the last vial of a batch.
    assert ua.call("Skills/Stoppering/Start", ME) == [True, 0]
    assert ua.call("Skills/Filling/Start", ME, 11.0, PLACE)[:2] == [False, E["OutOfRange"]]
    assert ua.call("Module/Stop", ME) == [True, 0]
    ua.expect("Module/State", M["Stopped"], timeout=40)
    for member in members:
        assert member.ua.value("Module/State") == M["Stopped"] and member.ua.value("Occupation/Occupied") is False
        assert member.sim.outputs_on() == []


def test_a_joint_skill_is_added_while_the_members_work(line):
    """What the two can do together changes in software only: a skill that runs one member after the other is created in
    the running program, while a run of both is under way, and is then called like any other."""
    data = read_spec(spec_file("fill-stop"))
    for name, member in data["members"].items():
        member["endpoints"]["pc"] = line.at[member["endpoints"]["pc"]]
    both = data["composites"]["FillAndStopper"]
    data["composites"]["StopperThenFill"] = {**both, "description": "One after the other", "execute": [
        "Stoppering", {"Filling": {"Volume": "Volume", "InsertPosition": "InsertPosition"}}]}
    wanted = Candidate(spec_file("fill-stop"), ModuleSpec.model_validate(data), "pc")
    ua = line.ua
    taken(line)
    run = ua.start("Skills/FillAndStopper/Start", ME, 2.0, PLACE)
    line.filler.ua.expect("Skills/Filling/State", S["Running"])
    done = push(line.client, "127.0.0.1", line.port, wanted)
    assert done[0].startswith("create StopperThenFill") and "verified by read-back" in done, done
    assert run.result(60)[:2] == [True, 0]                                    # nothing that ran noticed
    assert inspect(line.client, "127.0.0.1", line.port, [wanted]).drift.empty
    filling, stoppering = line.filler.ua.record("Skills/Filling/State"), line.press.ua.record("Skills/Stoppering/State")
    run = ua.start("Skills/StopperThenFill/Start", ME, 1.0, PLACE)
    line.press.ua.expect("Skills/Stoppering/State", S["Running"])
    assert line.filler.ua.value("Skills/Filling/State") != S["Running"]       # one after the other
    accepted, error, weight = run.result(60)
    assert (accepted, error) == (True, 0) and weight > 0.3
    assert S["Succeeded"] in filling and S["Succeeded"] in stoppering


def test_stop_and_abort_reach_the_members(line):
    """Stop in the middle ends the members' skills with their own stop procedures; an abort aborts them; a reset after
    it takes them again from where they are."""
    ua, members = line.ua, (line.filler, line.press)
    taken(line)
    run = ua.start("Skills/FillAndStopper/Start", ME, 1.0, PLACE)
    line.filler.ua.expect("Skills/Filling/State", S["Running"])
    time.sleep(1)
    assert ua.call("Module/Stop", ME) == [True, 0]
    assert run.result(20)[:2] == [True, E["Interrupted"]]
    ua.expect("Module/State", M["Stopped"], timeout=60)
    assert line.filler.sim.position("LinearAxis") == 0.0                      # its own Stop homed the needle
    assert [m.ua.value("Module/State") for m in members] == [M["Stopped"]] * 2

    taken(line)
    run = ua.start("Skills/FillAndStopper/Start", ME, 1.0, PLACE)
    line.filler.ua.expect("Skills/Filling/State", S["Running"])
    time.sleep(1)
    assert ua.call("Module/Abort", ME) == [True, 0]
    for member in members:
        member.ua.expect("Module/State", M["Aborted"], timeout=2)
        time.sleep(0.2)
        assert member.sim.outputs_on() == []
    assert run.result(5)[:2] == [True, E["Interrupted"]]
    assert ua.call("Module/Clear", ME) == [True, 0]
    for member in members:                            # Stopped, it holds nothing
        member.ua.expect("Occupation/Occupied", False, timeout=5)
    taken(line)
    assert ua.call("Skills/Stoppering/Start", ME) == [True, 0]


def test_a_member_somebody_else_holds_is_left_alone(line):
    """The reset fails, the member goes on under its owner; free again, it is taken."""
    ua, press = line.ua, line.press
    assert press.ua.call("Occupation/Occupy", "another client") == [True, 0]
    assert ua.call("Occupation/Occupy", ME) == [True, 0]
    assert ua.call("Module/Reset", ME) == [True, 0]
    ua.expect("Module/State", M["Aborted"], timeout=60)
    assert press.ua.value("Occupation/OccupiedBy") == "another client" and press.ua.value("Module/State") == M["Stopped"]
    assert press.ua.call("Occupation/Release", "another client") == [True, 0]
    assert ua.call("Module/Clear", ME) == [True, 0]
    taken(line)


def test_a_member_that_is_gone_fails_the_run(line):
    """Its controller switched off in the middle of a run: the run fails with ConnectionLost, the other member's skill
    is stopped, and the module can still be stopped."""
    ua = line.ua
    taken(line)
    run = ua.start("Skills/FillAndStopper/Start", ME, 9.0, PLACE)              # filling takes the longer
    line.press.ua.expect("Skills/Stoppering/State", S["Running"])
    line.off["StopperPress"]()
    assert run.result(40)[:2] == [True, E["ConnectionLost"]]
    ua.expect("Members/StopperPress/Connected", False, timeout=10)
    line.filler.ua.expect("Skills/Filling/State", S["Failed"], timeout=10)
    assert ua.call("Skills/Filling/Start", ME, 1.0, PLACE)[:2] == [True, 0]    # the other one still works
