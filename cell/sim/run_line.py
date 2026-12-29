"""Run the line's own 4diac program (cell/lines/aseptic.yaml) against the whole line in simulation, and say how it went.

    python cell/sim/run_line.py                                     # 6 vials
    python cell/sim/run_line.py --units 12 --volume 2 --reject 5    # every fifth vial does not pass the inspection
    python cell/sim/run_line.py --lose Stoppering2 --after 60       # unplug a module after 60 s: the line goes on
    python cell/sim/run_line.py --hold                              # stay up for UaExpert or the 4diac IDE until Ctrl+C

Needs FORTE built with every module (forte-runtime/build-modules.ps1). Nothing real is reached.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from line_sim import LINE, LineSim, Recorder  # noqa: E402
from modgen.library import STATES  # noqa: E402

BUILD = Path(__file__).resolve().parents[3] / "forte-runtime" / "fbe" / "build"
FORTE = (BUILD / "modules-win/output/bin/forte.exe" if sys.platform == "win32" else BUILD / "modules-linux/output/bin/forte")


def chart(bars: list[dict], width: int = 100) -> str:
    """The stations' work as text: a row for each, a unit's number where it is worked on."""
    if not bars:
        return ""
    begin, end = min(b["start"] for b in bars), max(b["end"] for b in bars)
    rows = {}
    for b in bars:
        row = rows.setdefault(b["station"], [" "] * (width + 1))
        a, z = (round((t - begin) / (end - begin) * width) for t in (b["start"], b["end"]))
        text = str(b["unit"]).ljust(max(1, z - a), "=" if b["ok"] else "x")[:max(1, z - a)]
        row[a:a + len(text)] = text
    names = max(map(len, rows))
    return "\n".join(f"{n:<{names}} |{''.join(r)}|" for n, r in rows.items()) + f"\n{'':<{names}}  0 s{f'{end - begin:.0f} s':>{width - 3}}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--units", type=int, default=6)
    parser.add_argument("--volume", type=float, default=1.0, help="mL")
    parser.add_argument("--reject", type=int, default=0, help="every n-th vial does not pass the inspection")
    parser.add_argument("--lose", help="switch this station's module off")
    parser.add_argument("--after", type=float, default=60.0, help="... after so many s")
    parser.add_argument("--speed", type=float, default=1.0, help="the robots' jobs that much quicker")
    parser.add_argument("--forte", type=Path, default=FORTE)
    parser.add_argument("--out", type=Path, help="write the run there (JSON): every change and the stations' work")
    parser.add_argument("--hold", action="store_true", help="do not start a batch: stay up until Ctrl+C")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="line-", ignore_cleanup_errors=True) as folder, \
            LineSim(args.forte, Path(folder), LINE, args.speed) as line:
        print(f"the line's program: opc.tcp://localhost:{line.port}{line.spec.opcua_root}", flush=True)
        for name, running in line.stations.items():
            print(f"  {name}: opc.tcp://localhost:{running.port}", flush=True)
        if args.hold:
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                return
        if args.reject:
            its = line.of("Inspection")
            for call in ("Occupation/Occupy", "Module/Reset"):
                assert its.call(call, "setup") == [True, 0]
            its.expect("Module/State", STATES["Idle"])
            assert its.call("Module/Start", "setup") == [True, 0]
            assert its.call("Skills/FailEvery/Start", "setup", args.reject)[:2] == [True, 0]
            assert its.call("Module/Stop", "setup") == [True, 0]
            its.expect("Module/State", STATES["Stopped"])
            assert its.call("Occupation/Release", "setup") == [True, 0]
        began = time.monotonic()
        line.ready()
        print(f"every module taken and homed in {time.monotonic() - began:.1f} s", flush=True)
        recorder, began = Recorder(line), time.monotonic()
        if args.lose:
            threading.Timer(args.after, line.stations[args.lose].stop).start()
        accepted, error, good, rejected, lost = line.ua.call("Skills/MakeBatch/Start", line.me, args.units, args.volume)
        took = time.monotonic() - began
        time.sleep(0.3)
        changes, bars = recorder.stop(), recorder.bars()
        print(f"MakeBatch({args.units}, {args.volume:g} mL): " + (f"{good:g} good, {rejected:g} rejected, {lost:g} lost" if accepted else "refused")
              + (f", error {error}" if error else "") + f", {took:.1f} s")
        print(chart(bars))
        if args.out:
            args.out.write_text(json.dumps({"units": args.units, "volume": args.volume, "seconds": round(took, 2), "good": good, "rejected": rejected,
                                            "lost": lost, "error": error, "stations": bars, "changes": changes}, indent=1), encoding="utf-8")
        assert line.ua.call("Module/Stop", line.me) == [True, 0]
        line.ua.expect("Module/State", STATES["Stopped"], timeout=60)
        assert line.ua.call("Occupation/Release", line.me) == [True, 0]


if __name__ == "__main__":
    main()
