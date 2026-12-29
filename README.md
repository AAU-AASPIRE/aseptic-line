<img src=".github/icon.png" alt="" width="96" align="right">

# aseptic-line

The AAU Smart Production Lab's aseptic filling line, built with AASPIRE: its modules' specs and
generated IEC 61499 programs, their simulator, the example line's AASs (the line, the planar table
and its shuttles, the modules and their components, three products and the process of each), the KUKA robots'
KRL programs and the evaluation of the CIRP paper.

| Folder | What |
| --- | --- |
| `cell/modules/` | The module specs: filling, stoppering, stoppering 2, capping; `combined/`: software modules out of several of them (`fill-stop.yaml`: fills one vial while another gets its stopper; an example, no station of the line); `python/`: the modules run in Python by modpy, loading, unloading and rejecting (the robots, on the research server) and inspection (the camera, on its own Raspberry Pi) |
| `cell/lines/` | The line's own program (`aseptic.yaml`): which module stands at which dock and the process of a unit, made by `modgen.lineaas` from the AASs in `lines/aas` (two orders' process graphs, the modules, a line with its modules elsewhere; `refresh.py` fetches them anew); from it modgen makes one 4diac program that controls the whole line, without a planner or agents |
| `cell/control/` | The 4diac projects generated from them by modgen (do not edit; regenerate) |
| `cell/robots/kuka/` | The robot modules' KRL programs (AaspireInfeed, AaspireOutfeed, AaspireReject), one to teach a nest with (AaspireTeach), one to look at the points with (AaspireLook), the globals modpy drives over the C3 Bridge (AaspireVars.dat) and the two arms' geometry for the tests (arm.py) |
| `cell/sim/` | The Modbus simulator of the modules' equipment, `run_module.py`, an OPC UA client; `run_line.py`: the whole line on this computer, controlled by its own program |
| `cell/examples/` | The example line's AASs: products, processes, precedence; `example_line.py` builds, checks and publishes them |
| `cell/eval/` | The CIRP paper's evaluation (each change online and by a restart, the planners timed, the figures) |
| `cell/tests/` | The line's tests: the example line, the vocabulary, and live tests against FORTE, the DMP and the Pis |

The AASPIRE repositories are cloned beside this one (`AAU-AASPIRE/<repo>`): the tools find the
ontologies, the FORTE runtime and the deployment there, and modgen finds this line's `cell/`.

```powershell
python -m modgen                                                  # regenerate cell/control from cell/modules
python cell/examples/example_line.py --out aas --publish http://localhost:8081 --target pi
python -m pytest cell/tests/test_example_line.py cell/tests/test_vocabulary.py
python cell/sim/run_line.py --units 6                             # the line's own program makes 6 vials, all simulated
python cell/sim/run_line.py --units 4 --process cell/lines/aas/Order0001.json   # ... made anew from another process graph
```

The documentation is the [AASPIRE site](https://aaspire.readthedocs.io) ([the line's page](https://github.com/AAU-AASPIRE/aaspire/blob/main/docs/lines/aseptic-line.md));
the team's working notes are in the private `aaspire-internal`. Part of [AASPIRE](https://github.com/AAU-AASPIRE/aaspire).
