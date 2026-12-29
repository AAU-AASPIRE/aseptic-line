"""The planar table in simulation, in real time: planar-controller with its simulated driver, over OPC UA as the lab's
(python -m planar), for the live tests and run_line.py. No Planar Motor software and no table is needed.

    python cell/sim/table_sim.py --port 4850 --at 120,120 --at 360,120 --at 600,120
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "planar-controller"))
from planar.layout import Layout  # noqa: E402
from planar.modules import PlanarController  # noqa: E402
from planar.opcua_server import OpcUaServer  # noqa: E402
from planar.sim_driver import SimDriver  # noqa: E402
from planar.statemachines import ModuleState  # noqa: E402

LAB = Layout(cols=3, rows=4)                # the lab's table: 720 x 960 mm


class RealTime(SimDriver):
    """The simulated driver, its shuttles where they would be now."""

    began = None

    def read(self):
        if self.began is None:
            self.began = time.monotonic()
        self.advance(time.monotonic() - self.began)
        return super().read()


async def start(control: PlanarController):
    """The table reset and started, and its shuttles with it, as the lab's controller does by itself."""
    for command, reached in (("Reset", ModuleState.IDLE), ("Start", ModuleState.EXECUTE)):
        with control.lock:
            control.table.command(command, "")
        while control.table.state != reached:
            await asyncio.sleep(0.05)


async def serve(port: int, places: list[tuple[float, float, float]], speed: float):
    """Serve the table, reset and started; the shuttles 1, 2, ... begin at ``places`` (mm, degrees)."""
    driver = RealTime(LAB, {i: (x / 1000, y / 1000, math.radians(rz)) for i, (x, y, rz) in enumerate(places, 1)})
    control = PlanarController(driver, sorted(driver.xbots), speed=speed)
    control.start()
    server = OpcUaServer(control, f"opc.tcp://127.0.0.1:{port}/", answer_when_done=True)
    await server.init()
    ready = asyncio.create_task(start(control))
    try:
        await server.run()
    finally:
        ready.cancel()
        control.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=4850)
    parser.add_argument("--at", action="append", help="where a shuttle begins: x,y[,degrees] in mm; one for each")
    parser.add_argument("--speed", type=float, default=0.5, help="m/s (the lab's: 0.5)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    places = [tuple([*map(float, text.split(",")), 0.0][:3]) for text in args.at or ["120,120", "360,120", "600,120"]]
    asyncio.run(serve(args.port, places, args.speed))


if __name__ == "__main__":
    main()
