"""The robots' KRL programs (cell/robots/kuka) run in Python against a robot that only writes down where it is sent.

The few statements they use are turned into Python line by line, so a name that is not declared, a block that is not closed
or a wrong height shows here and not in T1. The controller's own checks (reach, singularities) are not in it.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

KUKA = Path(__file__).resolve().parents[1] / "robots" / "kuka"
SHUTTLE = dict(X=250.0, Y=-240.0, Z=180.0, A=90.0, B=0.0, C=180.0)


class Array(dict):
    def __missing__(self, key):
        raise IndexError(key)


def frame(text: str) -> str:
    return "Frame(" + ", ".join(f"{k}={v}" for k, v in re.findall(r"([XYZABC])\s+(-?[\d.]+)", text)) + ")"


class Frame(SimpleNamespace):
    def copy(self):
        return Frame(**vars(self))


def expression(text: str) -> str:
    text = re.sub(r"\{[^}]*\}", lambda m: frame(m[0]), text)
    text = text.replace("<>", "!=").replace("$", "S_")
    text = re.sub(r"\b(AND|OR|NOT)\b", lambda m: m[0].lower(), text)
    text = re.sub(r"\bTRUE\b", "True", text)
    text = re.sub(r"\bFALSE\b", "False", text)
    text = re.sub(r"#(\w+)", r"'\1'", text)
    return re.sub(r"(?<![\w.\]])/(?!/)|(?<=\w)/(?=\w)", "//", text)          # the programs divide integers only


class Robot:
    """Loads the .dat and .src files and runs a routine; ``moves``: (kind, base, x, y, z, a, speed) in that base."""

    def __init__(self, *programs: str):
        self.moves, self.base, self.at, self.waited = [], None, None, 0
        tool = Array({6: Frame(X=0, Y=0, Z=110.7, A=0, B=0, C=0)})
        base = Array({6: Frame(X=5.0, Y=-240.0, Z=60.0, A=90.0, B=0.0, C=0.0)})
        zero = Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)
        self.v = dict(Frame=Frame, TOOL_DATA=tool, BASE_DATA=base, LOAD_DATA=Array({6: 0}), S_NULLFRAME=zero, S_AXIS_ACT="here", S_VEL=SimpleNamespace(), S_ACC=SimpleNamespace(),
                      S_VEL_AXIS={}, S_ACC_AXIS={}, move=self.move, relative=self.relative, home=lambda: self.moves.append(("HOME",)), wait=self.wait, value=lambda x: x.copy() if isinstance(x, Frame) else x)
        for name in ("AaspireVars", *programs):
            self.data(name)
        self.known = set(self.v)
        for name in ("AaspireMoves", *programs):
            self.source(name)

    def wait(self):
        self.waited = len(self.moves)

    def move(self, kind, where):
        if where == "here":
            return
        base = "nest" if self.v["S_BASE"] is self.v["BASE_DATA"][6] else "robot"
        assert self.v["S_TOOL"] is self.v["TOOL_DATA"][6] and where.B == 0 and where.C == 180
        self.at = where.copy()
        self.moves.append((kind, base, where.X, where.Y, round(where.Z, 3), where.A, self.v["S_VEL"].CP if kind == "LIN" else None))

    def relative(self, by):
        self.at.Z += by.Z
        self.moves.append(("UP", None, self.at.X, self.at.Y, round(self.at.Z, 3), self.at.A, self.v["S_VEL"].CP))

    def data(self, name):
        path = KUKA / f"{name}.dat"
        for line in path.read_text(encoding="utf8").splitlines() if path.exists() else ():
            line = line.split(";")[0].strip()
            if m := re.fullmatch(r"DECL (?:GLOBAL )?\w+ (\w+)\[\d+\]", line):
                self.v[m[1]] = Array()
            elif m := re.fullmatch(r"(?:DECL (?:GLOBAL )?\w+ )?(\w+(?:\[\d+\])?)\s*=\s*(.+)", line):
                exec(f"{m[1]} = {expression(m[2])}", self.v)

    def source(self, name):
        out, deep, shared = [], 0, [k for k in self.known if re.fullmatch(r"(AAS|TRAY)_\w+", k)]
        for line in (KUKA / f"{name}.src").read_text(encoding="utf8").splitlines():
            line = line.split(";")[0].strip()
            say = lambda text: out.append("    " * deep + text)
            if not line or line.startswith("&") or line.startswith("DECL ") or line.startswith(("GLOBAL INTERRUPT", "INTERRUPT", "BAS ")):
                continue
            if m := re.fullmatch(r"(?:GLOBAL )?(?:DEF|DEFFCT \w+)\s+(\w+)\s*\((.*)\)", line):
                assert deep == 0, f"{name}: {m[1]} begins in a block that is not closed"
                given = [p.split(":")[0].strip() for p in m[2].split(",") if p.strip()]
                assert all(len(n) <= 24 for n in (m[1], *given))
                say(f"def {m[1]}({', '.join(given)}):")
                deep = 1
                say(f"global {', '.join(shared)}")
            elif line in ("END", "ENDFCT"):
                deep -= 1
                assert deep == 0, f"{name}: a block is not closed"
            elif m := re.fullmatch(r"IF (.+) THEN", line):
                say(f"if {expression(m[1])}:"); deep += 1
            elif line == "ELSE":
                deep -= 1; say("else:"); deep += 1
            elif m := re.fullmatch(r"FOR (\w+)\s*=\s*(\d+) TO (\d+)", line):
                say(f"for {m[1]} in range({m[2]}, {m[3]} + 1):"); deep += 1
            elif line == "LOOP":
                say("while True:"); deep += 1
            elif m := re.fullmatch(r"SWITCH (.+)", line):
                say(f"which = {m[1]}"); say("if False: pass"); deep += 1
            elif m := re.fullmatch(r"CASE (\d+)", line):
                deep -= 1; say(f"elif which == {m[1]}:"); deep += 1
            elif line == "DEFAULT":
                deep -= 1; say("else:"); deep += 1
            elif line in ("ENDIF", "ENDFOR", "ENDLOOP", "ENDSWITCH"):
                deep -= 1
            elif m := re.fullmatch(r"WAIT FOR (.+)", line):
                say(f"while not ({expression(m[1])}): yield")
            elif line.startswith("WAIT SEC"):
                say("wait()")
            elif line.startswith("SPTP XHOME"):
                say("home()")
            elif m := re.fullmatch(r"(PTP|LIN) (.+)", line):
                say(f"move({m[1]!r}, {expression(m[2])})")
            elif m := re.fullmatch(r"LIN_REL (.+)", line):
                say(f"relative({expression(m[1])})")
            elif m := re.fullmatch(r"RETURN ?(.*)", line):
                say(f"return {expression(m[1])}")
            elif m := re.fullmatch(r"(\$?[\w.]+(?:\[\w+\])?)\s*=\s*(.+)", line):
                left = m[1].replace("$", "S_")
                if left in ("S_TOOL", "S_BASE", "S_LOAD"):
                    say(f"globals()[{left!r}] = {expression(m[2])}")
                else:
                    say(f"{left} = value({expression(m[2])})")
            elif re.fullmatch(r"\w+\s*\(.*\)", line):
                say(expression(line))
            else:
                raise AssertionError(f"{name}: not understood: {line}")
        for i, line in enumerate(out):                                           # a routine with only a comment in it
            if line.startswith("def ") and (i + 2 == len(out) or out[i + 2].startswith("def ")):
                out[i + 1] += "\n    pass"
        exec(compile("\n".join(out), name, "exec"), self.v)

    def job(self, number, slot=0):
        """As the module does it: the job and its slot with Start off, Start, the answer, Start off."""
        self.v.update(AAS_JOB=number, AAS_SLOT=slot, AAS_START=True)
        self.moves, self.waited = [], 0
        next(self.loop)
        done, error = self.v["AAS_DONE"], self.v["AAS_ERROR_CODE"]
        assert self.waited == len(self.moves), "it answers before the robot is there"
        assert done == (error == 0) and self.v["AAS_ERROR"] == (error != 0)
        self.v["AAS_START"] = False
        next(self.loop)
        assert self.v["AAS_READY"] and not self.v["AAS_DONE"]
        return error

    def start(self, program):
        self.loop = self.v[program]()
        next(self.loop)
        return self


def taught(program: str, **more) -> Robot:
    robot = Robot(program)
    robot.v.update(AAS_P_SHUTTLE=Frame(**SHUTTLE), AAS_NEST_A=90.0, **more)
    return robot.start(program)


@pytest.mark.parametrize("program, jobs", [("AaspireInfeed", (2, 3)), ("AaspireOutfeed", (2, 3)), ("AaspireReject", (2, 3))])
def test_nothing_moves_until_it_is_taught(program, jobs):
    robot = Robot(program).start(program)
    assert [robot.job(n, 101) for n in jobs] == [90, 90] and robot.moves == []
    assert robot.job(7) == 1 and robot.job(1) == 0


@pytest.mark.parametrize("program", ["AaspireInfeed", "AaspireOutfeed"])
def test_no_job_without_the_tool_or_the_nests_base(program):
    for name in ("TOOL_DATA", "BASE_DATA"):
        robot = taught(program)
        robot.v[name][6] = Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)
        assert robot.job(3, 101) == 90 and robot.moves == []


def test_a_vial_from_every_place_of_every_nest_onto_the_shuttle():
    robot = taught("AaspireInfeed")
    for nest, (z, over) in {1: (16.15, 8.15), 2: (-20.7, -17.7), 3: (31.8, 24.75), 4: (-0.45, -8.25)}.items():
        for slot in range(1, 26):
            x, y = (slot - 1) % 5 * 40.0, (slot - 1) // 5 * 40.0
            assert robot.job(2, nest * 100 + slot) == 0
            assert robot.moves == [("PTP", "nest", x, y, round(z + 90, 3), 90.0, None), ("LIN", "nest", x, y, round(z + 30, 3), 90.0, 0.1), ("LIN", "nest", x, y, z, 90.0, 0.02)]
            assert robot.job(3) == 0
            up, away = robot.moves[:2], robot.moves[2:]
            assert [m[4] for m in up] == [round(z + 30, 3), round(z + 90, 3)] and {m[0] for m in up} == {"UP"}
            assert [m[4] for m in away] == [pytest.approx(180 + over + 1 + d) for d in (90, 30, 0)] and {m[1:4] for m in away} == {("robot", 250.0, -240.0)}
            assert robot.job(1) == 0 and [m[0] for m in robot.moves] == ["UP", "UP", "HOME"]      # never sideways out of the holder
    assert robot.job(2, 126) == 91 and robot.job(2, 501) == 91 and robot.moves == []


def test_what_it_carries_passes_over_what_stands_in_the_nest():
    """The nest's top is 15 mm under the base's origin; a product's foot is this far under the tool point."""
    robot = Robot("AaspireInfeed")
    for nest, foot, cup, high in ((1, 63.15, 32, 65.3), (2, 26.3, 22, 32), (3, 79.3, 54, 81.3), (4, 46.55, 36, 64.55)):
        lowest = robot.v["AAS_NEST_Z"][nest] + robot.v["AAS_UP"] - foot
        assert lowest > -15 - cup + high + 5, nest


def test_from_the_shuttle_into_the_tray():
    robot = taught("AaspireOutfeed")
    assert robot.job(2) == 0 and robot.moves[-1][1:5] == ("robot", 250.0, -240.0, 188.15)
    assert robot.job(3, 107) == 0 and robot.moves[-1][1:5] == ("nest", 40.0, 40.0, 17.15)
    assert robot.job(1) == 0 and [m[0] for m in robot.moves] == ["UP", "UP", "HOME"]
    assert robot.job(2) == 0 and robot.job(3, 126) == 91 and robot.moves == []


def test_a_reject_into_the_bin():
    robot = taught("AaspireReject")
    assert robot.job(2) == 0 and robot.job(3) == 90                              # the bin is not taught
    robot = taught("AaspireReject", AAS_P_BIN=Frame(X=0.0, Y=250.0, Z=200.0, A=0.0, B=0.0, C=180.0))
    assert robot.job(2) == 0 and robot.job(3) == 0
    assert [m[0] for m in robot.moves] == ["UP", "UP", "LIN"] and robot.moves[-1][2:5] == (0.0, 250.0, 200.0)
    assert robot.job(1) == 0 and [m[0] for m in robot.moves] == ["HOME"]


def test_the_pins_heights_are_the_programs():
    """As cad/teaching has them, when that private folder is there."""
    text = KUKA.parents[3] / "aaspire-internal" / "cad" / "teaching" / "teaching.txt"
    if not text.exists():
        pytest.skip("no aaspire-internal beside this repository")
    robot, order = Robot("AaspireInfeed"), {"vial-19mm": 1, "vial-12mm": 2, "syringe": 3, "cartridge": 4}
    rows = dict(re.findall(r"^(vial-19mm|vial-12mm|cartridge|syringe)\s+(-?\d+\.\d+)\s+-?\d", text.read_text(encoding="utf8"), re.M))
    assert {order[k]: float(v) for k, v in rows.items()} == {k: pytest.approx(v) for k, v in robot.v["AAS_NEST_Z"].items()}
    assert math.isclose(robot.v["AAS_UP"], 90.0)
