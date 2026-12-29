"""The whole line on this computer, for the live tests and run_line.py: every module's own program with its simulator, the
planar table, and the line's program (cell/lines/aseptic.yaml) that controls them all. Each program runs in a process of
its own and is reached over OPC UA, as in the lab; only the machines are simulated. Another specification than the cell's
(of another process, or with the modules elsewhere: ``modgen.lineaas``) is generated into the folder first; its types are
the ones FORTE has, so it needs no other FORTE.

    with LineSim(forte, folder) as line:
        line.ready()                             # occupied, reset and started
        print(line.ua.call("Skills/MakeBatch/Start", line.me, 6))     # [Accepted, ErrorID, Good, Rejected, Lost]
"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from iec61499_mgmt.bootfile import deployment
from iec61499_mgmt.protocol import Client
from iec61499_mgmt.sysfile import load_application
from modgen import LINES, generate, load_line, spec_file, system_file
from modgen.library import STATES
from modgen.linespec import LineSpec
from modgen.module import app_name

SIM = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM))
from module_sim import ModuleSim, SimServer  # noqa: E402
from module_ua import ModuleUa  # noqa: E402

LINE = LINES / "aseptic.yaml"
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, process: subprocess.Popen, timeout: float = 90.0):
    """Wait until ``process`` listens on ``port``; long, as several lines may be starting at the same time."""
    deadline = time.monotonic() + timeout
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"{process.args[0]} ended with code {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return
        except OSError:
            if time.monotonic() > deadline:
                raise TimeoutError(f"nothing listens on port {port}") from None
            time.sleep(0.1)


@dataclass
class Running:
    """One program of the line: ``stop`` switches it off, as pulling its plug would."""
    port: int
    stop: object
    sim: ModuleSim | None = None
    ua: ModuleUa | None = field(default=None)


class LineSim:
    """The line, started by ``with`` and switched off after it."""

    me = "line_sim"

    def __init__(self, forte: Path, folder: Path, spec: Path | LineSpec = LINE, speed: float = 1.0,
                 at: list[str] | None = None):
        self.forte, self.folder, self.speed, self.at = Path(forte).resolve(strict=True), Path(folder), speed, at
        self.own = Path(spec) if not isinstance(spec, LineSpec) else None
        self.spec = spec if self.own is None else load_line(spec)
        self.stations: dict[str, Running] = {}
        self.dosed = 1.0                            # what the filling pump really gives of what it is asked for
        self.stack = ExitStack()

    def __enter__(self) -> "LineSim":
        try:
            self.start()
        except BaseException:
            self.stack.close()
            raise
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def process(self, name: str, port: int, *command) -> tuple[subprocess.Popen, object]:
        """Start a program; its output goes to ``<name>.log``."""
        folder = self.folder / name
        folder.mkdir(parents=True, exist_ok=True)
        log = (folder / "out.log").open("wb")
        started = subprocess.Popen([str(c) for c in command], cwd=folder, stdout=log, stderr=subprocess.STDOUT, **HIDDEN)

        def stop():
            if started.poll() is None:
                started.terminate()
                try:
                    started.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    started.kill()
                    started.wait(timeout=5)
            log.close()
        self.stack.callback(stop)
        wait_port(port, started)
        return started, stop

    def deploy(self, name: str, app, overrides: dict, container: str) -> tuple[int, object]:
        """A FORTE of its own with the application ``app``; its OPC UA port, and how to stop it."""
        management, port = free_port(), free_port()
        _, stop = self.process(name, management, self.forte, "-c", f"127.0.0.1:{management}", "-op", port)
        with Client("127.0.0.1", management) as client:
            for command in deployment(app, overrides=overrides, container=container):
                client.execute(command)
        return port, stop

    def module(self, name: str) -> Running:
        """A generated module with its Modbus simulator."""
        spec = self.spec.modules[name]
        sim, modbus = ModuleSim(spec), free_port()
        self.stack.enter_context(SimServer(sim, port=modbus))
        app = load_application(system_file(spec.project), app_name(spec, "pc"))
        ports = {k: v.replace(f":{spec.modbus.port}:", f":{modbus}:") for k, v in app.parameters.items() if v.startswith("'modbus[")}
        port, stop = self.deploy(name, app, ports, app_name(spec, "pc"))
        return Running(port, stop, sim)

    def python_module(self, name: str) -> Running:
        """A module that modpy runs, its devices simulated."""
        port = free_port()
        _, stop = self.process(name, port, sys.executable, "-m", "modpy", "serve", spec_file(self.spec.stations[name].module),
                               "--port", port, "--speed", self.speed)
        return Running(port, stop)

    def start(self):
        """Every module and the table at the same time, then the line's own program."""
        given, table = {}, free_port()
        at = [x for place in self.at or [] for x in ("--at", place)]

        def begin(name, make):
            try:
                given[name] = make()
            except Exception as e:
                given[name] = e
        jobs = {name: (lambda n=name: (self.python_module if spec_file(self.spec.stations[n].module).parent.name == "python" else self.module)(n))
                for name in self.spec.stations}
        jobs["table"] = lambda: Running(table, self.process("table", table, sys.executable, SIM / "table_sim.py", "--port", table, *at)[1])
        threads = [threading.Thread(target=begin, args=job) for job in jobs.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for name, found in given.items():
            if isinstance(found, Exception):
                raise RuntimeError(f"{name} did not start") from found
        self.table = given.pop("table")
        self.stations = given
        time.sleep(1.0)                             # FORTE's Modbus clients drop what is written before they are connected
        target = next(iter(self.spec.targets))
        ports = {s.endpoints[target]: self.stations[n].port for n, s in self.spec.stations.items()}
        ports[self.spec.table.endpoints[target]] = table
        app = load_application(self.system(), self.spec.line)
        ends = {k: f'"opc.tcp://127.0.0.1:{ports[v.strip(chr(34))]}"' for k, v in app.parameters.items() if k.endswith("Endpoint")}
        self.port, _ = self.deploy("line", app, ends, self.spec.line)
        self.ua = self.client(self.port, self.spec.line)
        self.ua.expect("Batch/Lost", 0.0, timeout=60)       # MakeBatch is the last to be initialised, after every connection
        for name, running in self.stations.items():
            if running.sim is not None and "Scale.Weight" in running.sim.values:
                self.weigh(name, running.sim)

    def weigh(self, name: str, sim: ModuleSim):
        """The simulated scale shows what was dosed: 1 g for each mL of the filling module's Volume (its pump is a time,
        with nothing in its Modbus image that says how much)."""
        ua, over = self.client(self.stations[name].port, self.spec.modules[name].module), threading.Event()

        def look():
            while not over.wait(0.2):
                try:
                    sim.values["Scale.Weight"] = round(float(ua.value("Skills/Filling/Parameters/Volume")) * self.dosed, 3)
                except Exception:
                    return                          # the module was switched off
        looking = threading.Thread(target=look, daemon=True)
        looking.start()
        self.stack.callback(lambda: (over.set(), looking.join(3)))

    def system(self) -> Path:
        """The line's 4diac system: the cell's own, or the one its specification gives."""
        if self.own is not None and self.own.resolve() == LINE.resolve():
            return system_file(self.spec.project)
        return generate(self.spec, self.folder / self.spec.project).root / f"{self.spec.project}.sys"

    def client(self, port: int, module: str) -> ModuleUa:
        ua = ModuleUa(port, module, timeout=900.0)          # a batch's Start answers when it has ended; FORTE waits 15 min
        self.stack.callback(ua.close)
        return ua

    def of(self, name: str) -> ModuleUa:
        """A client of a station's own module: what it does, seen from there."""
        running = self.stations[name]
        if running.ua is None:
            running.ua = self.client(running.port, self.spec.modules[name].module)
        return running.ua

    def ready(self, timeout: float = 100.0):
        """The line occupied, reset (every module homed) and started."""
        ok = [True, 0]
        assert self.ua.call("Occupation/Occupy", self.me) == ok
        assert self.ua.call("Module/Reset", self.me) == ok
        self.ua.expect("Module/State", STATES["Idle"], timeout=timeout)
        assert self.ua.call("Module/Start", self.me) == ok
        self.ua.expect("Module/State", STATES["Execute"])


class Recorder:
    """What the line shows on OPC UA, read ten times a second: the changes, with their time in s."""

    def __init__(self, line: LineSim, period: float = 0.1):
        self.ua, self.period, self.changes, self.stopped = line.ua, period, [], threading.Event()
        paths = [f"Shuttles/{i}/{v}" for i in range(1, line.spec.table.shuttles + 1) for v in ("Where", "Going", "Phase", "Unit", "Is", "ErrorID")]
        paths += [f"Stations/{n}/{v}" for n in line.spec.stations for v in ("Able", "Phase", "Unit", "Shuttle", "ErrorID")]
        paths += [f"Pools/{p.name}/Waiting" for p in line.spec.pools] + [f"Batch/{v}" for v in ("Started", "Good", "Rejected", "Lost")]
        self.nodes = {p: self.ua.node(p) for p in paths}
        self.now: dict = {}
        self.began = time.monotonic()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stopped.is_set():
            at = time.monotonic() - self.began
            for path, value in zip(self.nodes, self.ua.client.read_values(list(self.nodes.values()))):
                if self.now.get(path) != value:
                    self.now[path] = value
                    self.changes.append((round(at, 2), path, value))
            self.stopped.wait(self.period)

    def stop(self) -> list[tuple[float, str, object]]:
        self.stopped.set()
        self.thread.join(5)
        return self.changes

    def bars(self) -> list[dict]:
        """The stations' work as bars: {station, unit, shuttle, start, end, ok}."""
        state: dict = {}
        bars, open_ = [], {}
        for at, path, value in self.changes:
            state[path] = value
        state = {}
        i = 0
        while i < len(self.changes):                       # what was read together belongs together
            at = self.changes[i][0]
            touched = set()
            while i < len(self.changes) and self.changes[i][0] == at:
                _, path, value = self.changes[i]
                state[path] = value
                if path.startswith("Stations/"):
                    touched.add(path.split("/")[1])
                i += 1
            for name in touched:
                phase = state.get(f"Stations/{name}/Phase")
                if phase == 1 and name not in open_:
                    open_[name] = {"station": name, "unit": state[f"Stations/{name}/Unit"], "shuttle": state[f"Stations/{name}/Shuttle"], "start": at}
                elif phase != 1 and name in open_:
                    bars.append({**open_.pop(name), "end": at, "ok": phase != 3})
        return bars
