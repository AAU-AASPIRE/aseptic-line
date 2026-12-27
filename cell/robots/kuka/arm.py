"""The arms of the lab's KUKAs as their controllers have them: KR 3 R540 (KUKA1, KUKA4) and KR 4 R600 (KUKA5), for tests and computed points.

Lengths from the controllers themselves ($TIRORO, $TX3P3, $LENGTH_A, $LENGTH_B, $TFLWP, read 28 Dec 2026; RoboDK's models have the same), limits
their $SOFTN_END and $SOFTP_END. KUKA1's own $POS_ACT comes out of its $AXIS_ACT to 0.0001 mm. Millimetres, degrees. KUKA's signs: axis 1 turns clockwise seen from above, A, B, C turn about Z, Y, X.
"""
import math

import numpy as np

KR3 = dict(high=345.0, out=20.0, upper=260.0, step=20.0, fore=260.0, wrist=75.0,
           low=(-170, -170, -110, -175, -120, -350), top=(170, 50, 155, 175, 120, 350))
KR4 = dict(high=330.0, out=0.0, upper=290.0, step=20.0, fore=310.0, wrist=75.0,
           low=(-170, -195, -115, -185, -120, -350), top=(170, 40, 150, 185, 120, 350))


def turn(axis, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    m = np.eye(4)
    i, j = {'x': (1, 2), 'y': (2, 0), 'z': (0, 1)}[axis]
    m[i, i] = m[j, j] = c
    m[i, j], m[j, i] = -s, s
    return m


def move(x=0.0, y=0.0, z=0.0):
    m = np.eye(4)
    m[:3, 3] = x, y, z
    return m


def frame(x=0.0, y=0.0, z=0.0, a=0.0, b=0.0, c=0.0):
    """A KUKA frame {X, Y, Z, A, B, C} as a matrix."""
    return move(x, y, z) @ turn('z', a) @ turn('y', b) @ turn('x', c)


def values(m):
    """A matrix as a KUKA frame: X, Y, Z, A, B, C."""
    b = math.degrees(math.atan2(-m[2, 0], math.hypot(m[0, 0], m[1, 0])))
    a = math.degrees(math.atan2(m[1, 0], m[0, 0]))
    c = math.degrees(math.atan2(m[2, 1], m[2, 2]))
    return (*(float(v) for v in m[:3, 3]), a, b, c)


def links(arm, q):
    """The frames of the arm's seven parts for the axes q: base, then after each axis; the last is the flange, its Z out of it."""
    a1, a2, a3, a4, a5, a6 = q
    out = [np.eye(4)]
    for step in (turn('z', -a1) @ move(arm['out'], 0, arm['high']), turn('y', a2) @ move(arm['upper']), turn('y', a3) @ move(arm['fore'], 0, arm['step']),
                 turn('x', -a4), turn('y', a5), turn('x', -a6) @ move(arm['wrist']) @ turn('y', 90)):
        out.append(out[-1] @ step)
    return out


def flange(arm, q):
    return links(arm, q)[-1]


def axes(arm, want, near=None, limits=True):
    """All axes' angles that put the flange at ``want``, those nearest to ``near`` first; [] if it cannot be reached."""
    wrist = want @ np.linalg.inv(move(arm['wrist']) @ turn('y', 90))        # its X along the last axis
    x, y, z = wrist[:3, 3]
    upper, fore, bend = arm['upper'], math.hypot(arm['fore'], arm['step']), math.degrees(math.atan2(arm['step'], arm['fore']))
    found = []
    for back in (False, True):
        a1 = -math.degrees(math.atan2(y, x)) + (180 if back else 0)
        r, h = (-1 if back else 1) * math.hypot(x, y) - arm['out'], z - arm['high']
        d = math.hypot(r, h)
        if d > upper + fore or d < abs(upper - fore):
            continue
        for sign in (1, -1):
            up = math.degrees(math.atan2(h, r)) + sign * math.degrees(math.acos((upper**2 + d**2 - fore**2) / (2 * upper * d)))
            at = r - upper * math.cos(math.radians(up)), h - upper * math.sin(math.radians(up))
            a2 = -up
            a3 = -math.degrees(math.atan2(at[1], at[0])) + bend - a2
            over = turn('z', -a1) @ turn('y', a2 + a3)
            w = over[:3, :3].T @ wrist[:3, :3]                                            # Rx(-a4) Ry(a5) Rx(-a6)
            a5 = math.degrees(math.acos(max(-1.0, min(1.0, w[0, 0]))))
            for a5 in (a5, -a5):
                if abs(a5) < 1e-6:
                    a4, a6 = 0.0, -math.degrees(math.atan2(w[2, 1], w[1, 1]))
                else:
                    s = math.copysign(1, a5)
                    a4 = -math.degrees(math.atan2(s * w[1, 0], -s * w[2, 0]))
                    a6 = -math.degrees(math.atan2(s * w[0, 1], s * w[0, 2]))
                found.append([a1, a2, a3, a4, a5, a6])
    out = []
    for q in found:
        ways = [[v + 360 * k for k in (-1, 0, 1) if not limits or lo <= v + 360 * k <= hi] or None
                for v, lo, hi in zip(((v + 180) % 360 - 180 for v in q), arm['low'], arm['top'])]
        if None in ways:
            continue
        out.append([min(w, key=lambda v: abs(v - (near[i] if near is not None else 0))) for i, w in enumerate(ways)])
    return sorted(out, key=lambda q: max(abs(v - (near[i] if near is not None else 0)) for i, v in enumerate(q)))
