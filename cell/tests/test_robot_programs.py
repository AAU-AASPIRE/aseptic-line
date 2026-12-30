"""The robots' KRL programs (cell/robots/kuka) run in Python against a robot that only writes down where it is sent.

The few statements they use are turned into Python line by line, so a name that is not declared, a block that is not closed
or a wrong height shows here and not in T1. The arm is the lab's KR 3 (cell/robots/kuka/arm.py): where the programs work out its
axes, the place those axes bring the tool to is what counts. The controller's own checks are not in it.
"""
from __future__ import annotations

import ast
import math
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

KUKA = Path(__file__).resolve().parents[1] / "robots" / "kuka"
sys.path.insert(0, str(KUKA))
import arm as kuka  # noqa: E402

HOME = dict(A1=-45.0, A2=-90.0, A3=115.0, A4=0.0, A5=65.0, A6=45.0)
SHUTTLE = dict(X=240.0, Y=207.0, Z=190.8, A=-90.0, B=0.0, C=180.0)


class Array(dict):
    def __missing__(self, key):
        raise IndexError(key)


def frame(text: str) -> str:
    values = re.findall(r"(A[1-6]|[XYZABC])\s+(-?[\d.]+)", text)
    return ("Axes(" if "A1" in dict(values) else "Frame(") + ", ".join(f"{k}={v}" for k, v in values) + ")"


class Frame(SimpleNamespace):
    def copy(self):
        return type(self)(**vars(self))

    @property
    def m(self):
        return kuka.frame(self.X, self.Y, self.Z, self.A, self.B, self.C)

    @classmethod
    def of(cls, m):
        return cls(**dict(zip("XYZABC", kuka.values(m))))


class Axes(Frame):
    @property
    def q(self):
        return [getattr(self, f"A{i}") for i in range(1, 7)]


class Divide(ast.NodeTransformer):
    """KRL: two INTs divide to an INT, cut off."""

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return ast.Call(ast.Name("divide", ast.Load()), [node.left, node.right], []) if isinstance(node.op, ast.Div) else node


def divide(a, b):
    return a // b if isinstance(a, int) and isinstance(b, int) else a / b


def degrees(f):
    return lambda *a: math.degrees(f(*a))


def expression(text: str) -> str:
    text = re.sub(r"\{[^}]*\}", lambda m: frame(m[0]), text)
    text = text.replace("INV_POS($ROBROOT):$BASE:P:INV_POS($TOOL)", "product(inverse(S_ROBROOT), S_BASE, P, inverse(S_TOOL))")
    text = re.sub(r"INV_POS\(\$ROBROOT\):\$BASE:(\w)$", r"product(inverse(S_ROBROOT), S_BASE, \1, 1)", text)
    text = text.replace("INV_POS($BASE):$ROBROOT:AAS_AT", "product(inverse(S_BASE), S_ROBROOT, AAS_AT, 1)").replace("$AXIS_ACT.", "axes_now().")
    text = text.replace("$POS_ACT", "here()")                                  # in the base and with the tool of now
    text = text.replace("<>", "!=").replace("$", "S_")
    text = re.sub(r"\b(AND|OR|NOT)\b", lambda m: m[0].lower(), text)
    text = re.sub(r"\bTRUE\b", "True", text)
    text = re.sub(r"\bFALSE\b", "False", text)
    text = re.sub(r"#(\w+)", r"'\1'", text)
    return text


class Robot:
    """``zero``: how far the real axes are beside what the controller believes, its LIN and $POS_ACT with them (mastering). ``wrong``: what the axes of the real arm are beside the model's: a LIN ends right, as the controller knows them, a PTP to axes does not.
    Loads the .dat and .src files and runs a routine; ``moves``: (kind, base, x, y, z, a, speed) in that base; ``axes``: the
    arm's at each PTP."""

    def __init__(self, *programs: str, arm=kuka.KR3, root=None, wrong=(0, 0, 0, 0, 0, 0), zero=(0, 0, 0, 0, 0, 0)):
        self.wrong, self.zero, self.said, self.last = np.array(wrong, float), np.array(zero, float), None, None
        self.moves, self.axes, self.at, self.waited, self.arm = [], [], None, 0, arm
        tool = Array({6: Frame(X=0, Y=0, Z=110.7, A=0, B=0, C=0)})
        base = Array({6: Frame(X=90.0, Y=320.0, Z=119.0, A=-90.0, B=0.0, C=0.0), 7: Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)})
        zero = Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)
        self.root = np.eye(4) if root is None else root                          # $ROBROOT: the robot's foot in the controller's world
        self.v = dict(Frame=Frame, Axes=Axes, TOOL_DATA=tool, BASE_DATA=base, LOAD_DATA=Array({6: 0}), S_NULLFRAME=zero, S_AXIS_ACT="here", here=lambda: Frame.of(np.linalg.inv(self.v["S_BASE"].m) @ self.root @ self.said @ self.v["S_TOOL"].m), axes_now=lambda: self.last, S_APO=SimpleNamespace(), S_VEL=SimpleNamespace(), S_ACC=SimpleNamespace(),
                      S_VEL_AXIS={}, S_ACC_AXIS={}, move=self.move, halt=lambda: self.moves.append(("HALT",)), S_MODE_OP="T1", S_RED_T1=7, S_OV_PRO=100, wait=self.wait, value=lambda x: x.copy() if isinstance(x, Frame) else x,
                      S_LENGTH_A=arm["out"], S_LENGTH_B=arm["upper"], S_TIRORO=Frame(X=0, Y=0, Z=arm["high"], A=0, B=0, C=0), S_TX3P3=Frame(X=arm["fore"], Y=0, Z=arm["step"], A=0, B=90, C=0),
                      S_TFLWP=Frame(X=0, Y=0, Z=arm["wrist"], A=0, B=0, C=0), S_SOFTN_END=Array(enumerate(arm["low"], 1)), S_SOFTP_END=Array(enumerate(arm["top"], 1)),
                      S_ROBROOT=Frame.of(self.root), product=lambda a, b, c, d: Frame.of(a @ b.m @ c.m @ (np.eye(4) if isinstance(d, int) else d)), inverse=lambda a: np.linalg.inv(a.m), divide=divide, ABS=abs, SQRT=math.sqrt, ACOS=degrees(math.acos),
                      ATAN2=lambda y, x: math.degrees(math.atan2(y, x)) % 360, SIN=lambda a: math.sin(math.radians(a)), COS=lambda a: math.cos(math.radians(a)))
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
        base, tool = self.v["S_BASE"], self.v["S_TOOL"]
        assert tool is self.v["TOOL_DATA"][6] or tool is self.v["TOOL_DATA"].get(5)
        if isinstance(where, Axes):
            self.axes.append(where.q)
            if where is self.v["AAS_HOME"]:
                kind = "HOME"
            assert all(lo < v < hi for v, lo, hi in zip(where.q, self.arm["low"], self.arm["top"])) and where.A4 in (0, self.v["AAS_TRIM4"])
            self.last, said = where, kuka.flange(self.arm, np.array(where.q) + self.wrong)
            where = Frame.of(np.linalg.inv(base.m) @ self.root @ kuka.flange(self.arm, np.array(where.q) + self.wrong + self.zero) @ tool.m)
            where = Frame(**{k: round(v, 6) for k, v in vars(where).items()})
        else:
            assert not self.zero.any(), "a LIN of a robot that does not know its axes"
            said = None
        loose = 1e-4 + self.wrong.any() + (10 if kind == "HOME" and self.zero.any() else 0)
        assert abs(where.B) < loose and abs(abs(where.C) - 180) < loose
        self.at = np.linalg.inv(self.root) @ base.m @ where.m @ np.linalg.inv(tool.m)      # the flange, from the robot's foot
        self.said = self.at if said is None else said
        assert kuka.axes(self.arm, self.at), f"{kind}: out of the robot's reach"
        if kind == "HOME":
            self.moves.append((kind,))
            return
        place = next((k for k, b in {"tiles": 5, "nest": 6, "side": 7, "holder": 8, "side holder": 9}.items() if base is self.v["BASE_DATA"].get(b)), "robot")
        self.moves.append((kind, place, round(where.X, 3), round(where.Y, 3), round(where.Z, 3), round(where.A, 3), self.v["S_VEL"].CP if kind == "LIN" else None))

    def data(self, name):
        path = KUKA / f"{name}.dat"
        for line in path.read_text(encoding="utf8").splitlines() if path.exists() else ():
            line = line.split(";")[0].strip()
            if m := re.fullmatch(r"DECL (?:GLOBAL )?\w+ (\w+)\[\d+\]", line):
                self.v[m[1]] = Array()
            elif m := re.fullmatch(r"(?:DECL (?:GLOBAL )?\w+ )?(\w+(?:\[\d+\])?)\s*=\s*(.+)", line):
                exec(f"{m[1]} = {expression(m[2])}", self.v)

    def source(self, name, text=None):
        out, deep, shared = [], 0, [k for k in self.known if re.fullmatch(r"(AAS|TRAY)_\w+", k)]
        whole, given = set(), []
        for line in (text or (KUKA / f"{name}.src").read_text(encoding="utf8")).splitlines():
            line = line.split(";")[0].strip()
            if m := re.fullmatch(r"DECL INT (.+)", line):
                whole |= {v.strip() for v in m[1].split(",")}
            if m := re.fullmatch(r"DECL (FRAME|E6AXIS) (.+)", line):
                fresh = [v.strip() for v in m[2].split(",") if v.strip() not in given]
                if fresh and deep == 1:
                    out.extend(f"    {v} = Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)" for v in fresh)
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
            elif m := re.fullmatch(r"FOR (\w+)\s*=\s*(\d+) TO (\d+|N-1|N)", line):
                say(f"for {m[1]} in range({m[2]}, {m[3]} + 1):"); deep += 1
            elif m := re.fullmatch(r"WHILE (.+)", line):
                say(f"while {expression(m[1])}:"); deep += 1
            elif line == "LOOP":
                say("while True:"); deep += 1
            elif m := re.fullmatch(r"SWITCH (.+)", line):
                say(f"which = {m[1]}"); say("if False: pass"); deep += 1
            elif m := re.fullmatch(r"CASE (\d+(?:,\d+)*)", line):
                deep -= 1; say(f"elif which in ({m[1]},):"); deep += 1
            elif line == "DEFAULT":
                deep -= 1; say("else:"); deep += 1
            elif line in ("ENDIF", "ENDFOR", "ENDLOOP", "ENDWHILE", "ENDSWITCH"):
                deep -= 1
            elif m := re.fullmatch(r"WAIT FOR (.+)", line):
                say(f"while not ({expression(m[1])}): yield")
            elif line == "HALT":
                say("halt()")
            elif line.startswith("WAIT SEC"):
                say("wait()")
            elif m := re.fullmatch(r"(PTP|LIN) (.+?)(?: C_PTP)?", line):
                say(f"move({m[1]!r}, {expression(m[2])})")
            elif m := re.fullmatch(r"RETURN ?(.*)", line):
                say(f"return {expression(m[1])}")
            elif m := re.fullmatch(r"(\$?[\w.]+(?:\[\w+\])?)\s*=\s*(.+)", line):
                left = m[1].replace("$", "S_")
                if left in ("S_TOOL", "S_BASE", "S_LOAD", "S_OV_PRO"):
                    say(f"globals()[{left!r}] = {expression(m[2])}")
                else:
                    say(f"{left} = round({expression(m[2])})" if left in whole and "/" in m[2] else f"{left} = value({expression(m[2])})")
            elif re.fullmatch(r"\w+\s*\(.*\)", line):
                say(expression(line))
            else:
                raise AssertionError(f"{name}: not understood: {line}")
        for i, line in enumerate(out):                                           # a routine with only a comment in it
            if line.startswith("def ") and (i + 2 == len(out) or out[i + 2].startswith("def ")):
                out[i + 1] += "\n    pass"
        exec(compile(ast.fix_missing_locations(Divide().visit(ast.parse("\n".join(out)))), name, "exec"), self.v)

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
    robot.v.update(AAS_P_SHUTTLE=Frame(**SHUTTLE), AAS_NEST_A=0.0, AAS_HOME=Axes(**HOME), **more)
    if program != "AaspireReject":
        robot.v["AAS_HOLDS"].update({1: 1, 2: 0})
    return robot.start(program)


def nests(robot, first, second=0):
    """What the module's skill SetNests does: job 4."""
    robot.v["AAS_SET_HOLDS"] = first * 10 + second
    return robot.job(4)


def straight(moves, base, x, y, heights, last):
    """Only up or down over (x, y), through these heights to the last one: LIN, or joint by joint in steps of at most 10.1 mm."""
    z = [m[4] for m in moves]
    assert all(m[1] == base and abs(m[2] - x) < 0.01 and abs(m[3] - y) < 0.01 for m in moves)
    assert z == sorted(z, reverse=heights[0] > last) and abs(z[-1] - last) < 0.01
    assert all(any(abs(h - v) < 0.01 for v in z) for h in heights)
    kinds = {m[0] for m in moves}
    assert kinds == {"LIN"} or kinds == {"PTP"} and max(abs(a - b) for a, b in zip(z, z[1:])) < 10.1
    return kinds == {"PTP"}


@pytest.mark.parametrize("program, jobs", [("AaspireInfeed", (2, 3)), ("AaspireOutfeed", (2, 3)), ("AaspireReject", (2, 3))])
def test_nothing_moves_until_it_is_taught(program, jobs):
    robot = Robot(program).start(program)
    assert [robot.job(n, 101) for n in jobs] == [90, 90] and robot.moves == []
    assert robot.job(7) == 1 and robot.job(1) == 90


@pytest.mark.parametrize("program", ["AaspireInfeed", "AaspireOutfeed"])
def test_no_job_without_the_tool_or_the_nests_base(program):
    for name in ("TOOL_DATA", "BASE_DATA"):
        robot = taught(program)
        robot.v[name][6] = Frame(X=0, Y=0, Z=0, A=0, B=0, C=0)
        assert robot.job(3, 101) == 90 and robot.moves == []


def test_a_vial_from_every_place_of_every_nest_onto_the_shuttle():
    robot, bent = taught("AaspireInfeed"), set()
    for nest, (z, over, drop) in {1: (13.65, 5.65, 14), 2: (-20.7, -17.7, 1), 3: (31.8, 24.75, 45), 4: (-0.45, -8.25, 12)}.items():
        assert nests(robot, nest) == 0
        for slot in range(1, 26):
            x, y = (slot - 1) % 5 * 40.0, (slot - 1) // 5 * -40.0                                 # as one reads
            assert robot.job(2, nest * 100 + slot) == 0
            first, *down = robot.moves
            assert first[:2] == ("PTP", "nest") and first[2:5] == pytest.approx((x, y, z + 90), abs=0.01)
            steps = straight(down, "nest", x, y, (z + 30,), z)
            if steps:
                bent.add((nest, slot))
            assert robot.job(3) == 0
            n = next(i for i, m in enumerate(robot.moves) if m[1] == "robot")
            assert straight(robot.moves[:n], "nest", x, y, (z + 30, z + 90), z + 90) == steps
            assert robot.moves[n][0] == "LIN"                                                       # across, 90 mm over both
            assert not straight(robot.moves[n:], "robot", 240.0, 207.0, [190.8 + over + drop + d for d in (90, 30)], 190.8 + over + drop)
            assert robot.job(1) == 0 and [m[0] for m in robot.moves] == ["LIN", "LIN", "HOME"]      # never sideways out of the holder
    assert bent and {(slot - 1) % 5 for _, slot in bent} <= {3, 4}                                  # only nearest to the robot
    assert robot.job(2, 426) == 91 and robot.job(2, 501) == 91 and robot.job(2, 126) == 94 and robot.moves == []


@pytest.mark.parametrize("program, job", [("AaspireInfeed", 2), ("AaspireOutfeed", 3)])
def test_a_nest_in_the_other_holder(program, job):
    """Syringes in the holder at the table's side, the others in the first: each found in its own base, the gripper turned as it was."""
    robot = taught(program, AAS_NEST_A7=-90.0)
    assert robot.job(job, 307) == 94 and robot.moves == []                                # nobody said where the syringes are
    assert nests(robot, 1, 3) == 0 and robot.moves == [] and dict(robot.v["AAS_HOLDS"]) == {1: 1, 2: 3}
    assert robot.job(job, 307) == 90 and robot.moves == []                                # its base is not filled in
    robot.v["BASE_DATA"][7] = Frame(X=160.0, Y=90.0, Z=119.0, A=0.0, B=0.0, C=0.0)          # turned by 90 degrees to the first
    for nest, where, turn in ((3, "side", -90.0), (1, "nest", 0.0), (3, "side", -90.0)):
        z = robot.v["AAS_NEST_Z"][nest] + (robot.v["AAS_DROP"][nest] if job == 3 else 0)
        assert robot.job(job, nest * 100 + 7) == 0
        assert robot.moves[-1][1:6] == pytest.approx((where, 40.0, -40.0, z, turn), abs=0.01)
        if job == 2:
            assert robot.job(3) == 0 and {m[1] for m in robot.moves} == {where, "robot"}      # up out of the holder it was in
        assert robot.job(1) == 0
    assert nests(robot, 5) == 91 and nests(robot, 1, 7) == 91 and dict(robot.v["AAS_HOLDS"]) == {1: 1, 2: 3}
    assert nests(robot, 3, 0) == 0 and robot.job(job, 307) == 0 and robot.moves[-1][1] == "nest" and robot.job(1) == 0
    assert robot.job(job, 107) == 94 and robot.job(job, 326) == 91 and robot.moves == []


@pytest.mark.parametrize("program, job", [("AaspireInfeed", 2), ("AaspireOutfeed", 3)])
def test_the_same_nest_in_both_holders(program, job):
    """Slots 26 to 50 are the second holder's, given or counted."""
    robot = taught(program, AAS_NEST_A7=-90.0)
    robot.v["BASE_DATA"][7] = Frame(X=160.0, Y=90.0, Z=119.0, A=0.0, B=0.0, C=0.0)
    assert nests(robot, 1, 1) == 0
    for slot, where, x, y in ((25, "nest", 160.0, -160.0), (26, "side", 0.0, 0.0), (32, "side", 40.0, -40.0)):
        assert robot.job(job, 100 + slot) == 0 and robot.moves[-1][1:4] == pytest.approx((where, x, y), abs=0.01)
        assert robot.job(1) == 0
    assert robot.job(job, 150) == 0 and robot.job(1) == 0 and robot.job(job, 151) == 91
    robot.v["TRAY_COUNTED"] = 49
    for where, x, y in (("side", 160.0, -160.0), ("nest", 0.0, 0.0)):                      # counted: 50, then 1 again
        assert robot.job(job) == 0 and robot.moves[-1][1:4] == pytest.approx((where, x, y), abs=0.01) and robot.job(1) == 0


WRONG = (0.06, 0.12, 0.15, 0.0, 0.08, 0.0)                 # degrees: about 2 mm at the tool, as KUKA4 was beside slot 25 on 28 Dec 2026


def test_joint_by_joint_it_puts_right_what_its_arm_is_beside():
    """An arm that ends 1 to 3 mm beside a place it goes to by axes: in the nest it stands right all the same, and comes out straight."""
    robot = Robot("AaspireOutfeed", wrong=WRONG)
    robot.v.update(AAS_P_SHUTTLE=Frame(**SHUTTLE), AAS_NEST_A=0.0, AAS_HOME=Axes(**HOME))
    robot.start("AaspireOutfeed")
    bent, first = 0, []
    for nest in (1, 2, 3, 4):
        assert nests(robot, nest) == 0
        for slot in range(1, 26):
            x, y, z = (slot - 1) % 5 * 40.0, (slot - 1) // 5 * -40.0, robot.v["AAS_NEST_Z"][nest] + robot.v["AAS_DROP"][nest]
            assert robot.job(2) == 0 and robot.job(3, nest * 100 + slot) == 0
            down = [m for m in robot.moves if m[1] == "nest"]
            assert np.abs(np.subtract(down[-1][2:5], (x, y, z))).max() < 0.2, (nest, slot)
            if down[-1][0] == "PTP":
                bent += 1
                first.append(max(abs(np.subtract(down[1][2:5], (x, y, z + 90)))))                      # the first by axes, over the nest
                assert all(max(abs(m[2] - x), abs(m[3] - y)) < 0.4 for m in down[2:])
            at = robot.at[:3, 3].copy()
            assert robot.job(1) == 0 and robot.moves[-1] == ("HOME",)
            foot = robot.v["BASE_DATA"][6].m @ np.array([x, y, 0, 1])                                  # out of it over the same point
            assert all(max(abs(m[2] - foot[0]), abs(m[3] - foot[1])) < 0.6 for m in robot.moves[:-1]), (nest, slot, at)
    assert 5 < bent < 25 and min(first) > 1.0


def test_an_axis_4_whose_mastering_is_off():
    """KUKA1, 28 Dec 2026: it says 0 and axis 4 stands at 5.9. With AAS_TRIM4 it is upright and right in every place, and comes out straight."""
    robot = Robot("AaspireInfeed", zero=(0, 0, 0, 5.9, 0, 0))
    robot.v.update(AAS_P_SHUTTLE=Frame(**SHUTTLE), AAS_NEST_A=0.0, AAS_HOME=Axes(**HOME), AAS_TRIM4=-5.9)
    robot.start("AaspireInfeed")
    for nest in (1, 3, 4):
        assert nests(robot, nest) == 0
        for slot in range(1, 26):
            x, y, z = (slot - 1) % 5 * 40.0, (slot - 1) // 5 * -40.0, robot.v["AAS_NEST_Z"][nest]
            assert robot.job(2, nest * 100 + slot) == 0
            assert straight(robot.moves[1:], "nest", x, y, (z + 30,), z)
            assert robot.job(3) == 0
            n = next(i for i, m in enumerate(robot.moves) if m[1] == "robot")
            assert straight(robot.moves[:n], "nest", x, y, (z + 30, z + 90), z + 90)
            over = 190.8 + robot.v["AAS_SHUTTLE_Z"][nest] + robot.v["AAS_DROP_SHUTTLE"][nest]
            assert straight(robot.moves[n:], "robot", 240.0, 207.0, (over + 90, over + 30), over)
            assert robot.job(1) == 0 and robot.moves[-1] == ("HOME",) and straight(robot.moves[:-1], "robot", 240.0, 207.0, (over + 30, over + 90), over + 90)


def test_an_arm_far_beside_its_place_does_not_go_down():
    robot = Robot("AaspireOutfeed", wrong=(3.0, 0, 0, 0, 0, 0))
    robot.v.update(AAS_P_SHUTTLE=Frame(**SHUTTLE), AAS_NEST_A=0.0, AAS_HOME=Axes(**HOME))
    robot.start("AaspireOutfeed")
    assert nests(robot, 2) == 0 and robot.job(2) == 0 and robot.job(3, 210) == 93
    assert min(m[4] for m in robot.moves if m[1] == "nest") > robot.v["AAS_NEST_Z"][2] + 85
    assert robot.job(1) == 0


def test_loading_at_the_shuttle_takes_the_product_and_the_shift_it_is_given():
    """Also with no pick from a nest before it: to try KUKA1 at the shuttle alone."""
    robot = taught("AaspireInfeed")
    for product, z in ((0, 19.65), (3, 69.75), (4, 3.75)):
        robot.v.update(AAS_PRODUCT=product, AAS_OFFSET_X=1.5, AAS_OFFSET_Y=-0.5, AAS_OFFSET_Z=15.0)
        assert robot.job(3) == 0 and robot.moves[-1][1:5] == pytest.approx(("robot", 241.5, 206.5, 190.8 + z + 15), abs=0.01)
    robot.v.update(AAS_PRODUCT=0, AAS_OFFSET_X=0.0, AAS_OFFSET_Y=0.0, AAS_OFFSET_Z=0.0)
    assert nests(robot, 3) == 0 and robot.job(2, 305) == 0 and robot.job(3) == 0 and robot.moves[-1][4] == pytest.approx(190.8 + 24.75 + 45, abs=0.01)      # that of the nest it came from


def test_the_axes_are_the_arms_own():
    """AAS_AXES against the arm's own ways to the same place."""
    for arm in (kuka.KR3, kuka.KR4):
        robot = Robot("AaspireInfeed", arm=arm)
        robot.v["AAS_FRAMES"](0)
        reached = 0
        for x in range(-400, 401, 80):
            for y in range(-400, 401, 80):
                for z in (100, 200, 300):
                    place = Frame(X=x, Y=y, Z=z, A=35.0, B=0.0, C=180.0)
                    q = robot.v["AAS_AXES"](place)
                    ways = kuka.axes(arm, place.m @ np.linalg.inv(robot.v["S_TOOL"].m), q.q)
                    if robot.v["AAS_REACH"]:
                        reached += 1
                        assert min(max(abs(a - b) for a, b in zip(q.q, w)) for w in ways) < 1e-3 or abs(q.A5) < 1e-3
        assert reached > 100
        robot.v["AAS_AXES"](Frame(X=300, Y=0, Z=200, A=0.0, B=10.0, C=180.0))
        assert not robot.v["AAS_REACH"]


def test_out_of_reach_is_an_error_and_nothing_moves():
    robot = taught("AaspireInfeed")
    robot.v["BASE_DATA"][6].X = 760.0
    assert robot.job(2, 125) == 92 and robot.moves == []


def test_what_it_carries_passes_over_what_stands_in_the_nest():
    """The nest's top is 15 mm under the base's origin; a product's foot is this far under the tool point."""
    robot = Robot("AaspireInfeed")
    for nest, foot, cup, high in ((1, 63.15, 32, 65.3), (2, 26.3, 22, 32), (3, 79.3, 54, 81.3), (4, 46.55, 36, 64.55)):
        lowest = robot.v["AAS_NEST_Z"][nest] + robot.v["AAS_UP"] - foot
        assert lowest > -15 - cup + high + 5, nest


def test_from_the_shuttle_into_the_tray():
    robot = taught("AaspireOutfeed")
    assert robot.job(2) == 0 and robot.moves[-1][1:5] == pytest.approx(("robot", 240.0, 207.0, 196.45))
    assert robot.job(3, 107) == 0 and robot.moves[-1][1:5] == pytest.approx(("nest", 40.0, -40.0, 27.65))    # AAS_DROP over its place
    assert robot.job(1) == 0 and [m[0] for m in robot.moves] == ["LIN", "LIN", "HOME"]
    assert robot.moves[1][1:5] == pytest.approx(("robot", 50.0, 280.0, 236.65), abs=0.01)                # straight up, in the robot's own base
    assert robot.job(2) == 0 and robot.job(3, 126) == 91 and robot.moves == []


def test_a_robot_whose_foot_is_not_the_worlds_origin():
    """KUKA4 as its controller has it ($ROBROOT, 28 Dec 2026): points and base in its world, and the arm goes where it did."""
    root = kuka.frame(1080.0, 840.0, 15.0, 180.0)
    there = {}
    for name, at in {"origin": np.eye(4), "KUKA4": root}.items():
        robot = Robot("AaspireOutfeed", root=at)
        robot.v["BASE_DATA"][6] = Frame.of(at @ robot.v["BASE_DATA"][6].m)
        robot.v.update(AAS_P_SHUTTLE=Frame.of(at @ Frame(**SHUTTLE).m), AAS_NEST_A=0.0, AAS_HOME=Axes(**HOME))
        robot.start("AaspireOutfeed")
        there[name] = []
        for job, slot in ((2, 0), (3, 107), (1, 0), (2, 0), (3, 205), (1, 0)):          # 205: over it axis 5 passes 0
            robot.v["AAS_HOLDS"][1] = slot // 100 or robot.v["AAS_HOLDS"][1]
            assert robot.job(job, slot) == 0
            there[name].append(robot.at)
        there[name] += [np.array(q)[:, None] for q in robot.axes]
    assert len(there["origin"]) == len(there["KUKA4"]) > 20
    assert all(np.abs(a - b).max() < 1e-3 for a, b in zip(there["origin"], there["KUKA4"]))


def test_a_reject_into_the_bin():
    robot = taught("AaspireReject")
    assert robot.job(2) == 0 and robot.job(3) == 90                              # the bin is not taught
    robot = taught("AaspireReject", AAS_P_BIN=Frame(X=240.0, Y=0.0, Z=195.0, A=-90.0, B=0.0, C=180.0))
    assert robot.job(2) == 0 and robot.job(3) == 0
    assert robot.moves[2][2:5] == (240.0, 0.0, 195.0 + 90.0)                     # up from the shuttle, then in high over the bin
    straight(robot.moves[3:], "robot", 240.0, 0.0, [225.0, 195.0], 195.0)
    assert robot.job(1) == 0 and robot.moves[-1][0] == "HOME" and robot.moves[-2][4] == 195.0 + 90.0
    robot = taught("AaspireReject", AAS_P_BIN=Frame(X=900.0, Y=0.0, Z=195.0, A=-90.0, B=0.0, C=180.0))
    assert robot.job(2) == 0 and robot.job(3) == 92                              # too far: it stays over the shuttle


@pytest.mark.parametrize("mode, cut, asked", [("T1", 7, 100), ("T1", 50, 32), ("T1", 100, 16), ("AUT", 7, 16)])
def test_the_ways_between_the_places_are_not_slower_in_t1_than_they_must_be(mode, cut, asked):
    """What T1 leaves of the speed asked for (``cut`` percent) is what automatic has, or as near as it comes."""
    robot = taught("AaspireOutfeed", S_MODE_OP=mode, S_RED_T1=cut)
    assert robot.job(1) == 0 and set(robot.v["S_VEL_AXIS"].values()) == {asked}
    assert mode == "AUT" or asked * cut / 100 <= 16


@pytest.mark.parametrize("program", ["AaspireOutfeed", "AaspireReject"])
def test_a_product_is_counted_as_taken_once_it_is_up_off_the_shuttle(program):
    """The shuttle goes when AAS_TAKEN is one more: not before the robot stands AAS_UP over it, and before it goes anywhere else;
    nor while it picks, also not where it first rises from a pick that was broken off."""
    robot = taught(program, AAS_P_BIN=Frame(X=100.0, Y=220.0, Z=300.0, A=-90.0, B=0.0, C=180.0))
    move, counts = robot.v["move"], []
    robot.v["move"] = lambda kind, where: where == "here" or (counts.append(robot.v["AAS_TAKEN"]), move(kind, where))
    assert robot.v["AAS_TAKEN"] == 1                                                                # 0 is no answer
    for n in (1, 2):
        assert robot.job(2, 0) == 0 and robot.job(2, 0) == 0 and set(counts) == {n}
        low = robot.moves[-1][4]
        counts.clear()
        assert robot.job(3, 101 if program == "AaspireOutfeed" else 0) == 0
        up = [m for m, count in zip(robot.moves, counts) if count == n]
        assert up[-1][1] == "robot" and up[-1][4] == pytest.approx(low + 90.0, abs=0.01) and set(counts) == {n, n + 1}
        assert robot.moves[len(up)][2:4] != pytest.approx(up[-1][2:4], abs=1.0)                     # the next one is across
        counts.clear()
        assert robot.job(1) == 0 and set(counts) == {n + 1}
        counts.clear()


def test_look_halts_over_each_point_and_touches_none():
    ways = {1: ("tiles", [(0, 0), (240, 0), (240, 240), (0, 240)], 0), 2: ("holder", [(0, 0), (217, 0), (217, 218), (0, 218)], 0),
            3: ("robot", [(240, 207)], 196.45), 4: ("nest", [(0, 0), (160, 0), (160, -160), (0, -160)], 13.65)}
    ways[5], ways[6] = ("side holder", *ways[2][1:]), ("side", *ways[4][1:])
    text = (KUKA / "AaspireLook.src").read_text(encoding="utf8")
    for what, (base, points, z) in ways.items():
        robot = taught("AaspireInfeed")
        robot.moves = []
        robot.source("AaspireLook", text.replace("WHAT=1\n", f"WHAT={what}\n", 1) if what > 1 else text)
        robot.v["BASE_DATA"][5], robot.v["BASE_DATA"][8] = Frame(X=120.0, Y=120.0, Z=55.0, A=0.0, B=0.0, C=0.0), Frame(X=-107.0, Y=347.0, Z=77.0, A=-90.0, B=0.0, C=0.0)
        robot.v["BASE_DATA"][7], robot.v["BASE_DATA"][9] = Frame(X=160.0, Y=90.0, Z=119.0, A=0.0, B=0.0, C=0.0), Frame(X=133.0, Y=-107.0, Z=77.0, A=0.0, B=0.0, C=0.0)
        robot.v["AAS_NEST_A7"] = -90.0
        robot.v["TOOL_DATA"][5] = Frame(X=0, Y=0, Z=160.7, A=0, B=0, C=0)
        robot.v["AAS_LOOK_X"].update({1: 0.0, 2: 240.0, 3: 240.0, 4: 0.0})
        robot.v["AAS_LOOK_Y"].update({1: 0.0, 2: 0.0, 3: 240.0, 4: 240.0})
        robot.v["AAS_LOOK_A"] = -90.0
        robot.v["AaspireLook"]()
        halts = [i for i, m in enumerate(robot.moves) if m == ("HALT",)]
        assert robot.moves[0] == robot.moves[-1] == ("HOME",)
        assert [robot.moves[i - 1][1:5] for i in halts] == [pytest.approx((base, x, y, z + 30), abs=0.01) for x, y in points]
        assert min(m[4] for m in robot.moves if len(m) > 1) > z + 29.9


def test_the_pins_heights_are_the_programs():
    """As cad/teaching has them, when that private folder is there."""
    text = KUKA.parents[3] / "aaspire-internal" / "cad" / "teaching" / "teaching.txt"
    if not text.exists():
        pytest.skip("no aaspire-internal beside this repository")
    robot, order = Robot("AaspireInfeed"), {"vial-19mm": 1, "vial-12mm": 2, "syringe": 3, "cartridge": 4}
    rows = dict(re.findall(r"^(vial-19mm|vial-12mm|cartridge|syringe)\s+(-?\d+\.\d+)\s+-?\d", text.read_text(encoding="utf8"), re.M))
    seen = {1: -2.5}                   # KUKA4, 28 Dec 2026: the big vial's lip is higher than drawn, so it is held lower; 0 again once the drawing has its real height
    assert {order[k]: float(v) + seen.get(order[k], 0) for k, v in rows.items()} == {k: pytest.approx(v) for k, v in robot.v["AAS_NEST_Z"].items()}
    assert math.isclose(robot.v["AAS_UP"], 90.0)
