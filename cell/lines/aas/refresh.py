"""Write what a line program is made from (modgen.lineaas) beside this file: python cell/lines/aas/refresh.py (a minute)

    modules.json      the lab's modules, their docks at the table as in the lab (deploy's places.yaml), and the table
    Order0014.json    an order of 2 mL vials, planned: its process graph and its product. With capping
    Order0001.json    an order of vials filled twice, a stopper after each fill (from bt-controller, as the central control has it)

They are cut down to what the derivation reads (names, points, offered capabilities, the Start of the skills); the whole
AASs are on the line's AAS server, which it reads as well (--server)."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace as At
import warnings

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[3]
ORDERS = {"Order0014": "line_envs.json", "Order0001": "two_fills_envs.json"}
KEPT = {"AssetInterfacesDescription", "Skills", "CapabilityDescription", "Variables", "ProcessStructures", "ProductionSequence"}
WORDS = ("description", "displayName", "embeddedDataSpecifications", "administration")


def modules() -> list[dict]:
    """The lab's line, from the modules' specifications: the table, and each module where it stands."""
    sys.path[:0] = [str(HERE.parents[1] / "examples"), str(WORKSPACE / "deploy")]
    import example_line as example
    from modreg.frames import place
    from register import fixed_places, places, pose
    table, fixed = places()[0], fixed_places()

    def put(spec: Path, where: str, at: dict) -> dict:
        return place(example.resource(spec, where), "ModuleBase", example.table_base(), At(x=at["x"], y=at["y"], z=0.0, rx=0.0, ry=0.0, rz=at["yaw"]))
    return [example.planar_table("lab")[0], *example.build("pi", "lab")[0].values(),
            put(example.SPECS / "stoppering-2.yaml", "pi", pose(table, "north", 0)),
            *[put(example.SPECS / "python" / f"{n.lower()}.yaml", "lab", fixed[n]["pose"]) for n in ("Loading", "Unloading", "Rejecting")]]


def bare(value):
    """Without the words for people."""
    if isinstance(value, dict):
        return {k: bare(v) for k, v in value.items() if k not in WORDS}
    return [bare(v) for v in value] if isinstance(value, list) else value


def only(element: dict | None, *names: str):
    """Of an element's own elements those with these names."""
    held = "submodelElements" if element and "submodelElements" in element else "value"
    if element is not None:
        element[held] = [e for e in element[held] if e["idShort"] in names]
    return element


def slim(env: dict) -> dict:
    from modreg.match import offered
    from modsync.aasjson import at, submodel
    does = [c for c in offered(env)]
    skills = {k["keys"][-1]["value"] for c in does for k in c.realized_by}
    found = {"assetAdministrationShells": bare(env["assetAdministrationShells"]),
             "submodels": [bare(s) for s in env["submodels"] if s["idShort"] in KEPT]}
    found["assetAdministrationShells"][0]["submodels"] = [r for r, s in zip(found["assetAdministrationShells"][0]["submodels"], env["submodels"])
                                                          if s["idShort"] in KEPT]
    if "/Resource/" not in str(env["assetAdministrationShells"][0]["assetInformation"].get("assetType")):
        return found                                                              # a process, a product
    if variables := only(submodel(found, "Variables"), "Measurements"):
        only(at(variables, "Measurements"), "Coordinates")
    for skill in (only(submodel(found, "Skills"), *skills) or {}).get("submodelElements", []):
        only(skill, "Start", "Deployment")
    if interface := at(submodel(found, "AssetInterfacesDescription"), "interface_opcua"):
        only(submodel(found, "AssetInterfacesDescription"), "interface_opcua")
        only(interface, "EndpointMetadata")
        only(at(interface, "EndpointMetadata"), "base")
    names = {c.container["idShort"] for c in does}
    for held in (submodel(found, "CapabilityDescription") or {}).get("submodelElements", []):
        held["value"] = [c for c in held["value"] if c["idShort"] in names]
    return found


def write(name: str, envs: list[dict]):
    """One AAS to a line, so that a change shows."""
    text = "[\n" + ",\n".join(json.dumps(slim(e), ensure_ascii=False, separators=(",", ":")) for e in envs) + "\n]\n"
    (HERE / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
    print(f"{name}.json: {len(envs)} AASs, {len(text) // 1024} kB")


def order(name: str, file: str) -> list[dict]:
    given = json.loads((WORKSPACE / "bt-controller" / "tests" / "fixtures" / file).read_text(encoding="utf-8"))
    envs = given if isinstance(given, list) else given["envs"]
    process = next(e for e in envs if e["assetAdministrationShells"][0]["idShort"] == f"{name}Process")
    text = json.dumps(process)
    return [process, *[e for e in envs if "/Product" in str(e["assetAdministrationShells"][0]["assetInformation"].get("assetType"))
                       and any(s["id"] in text for s in e["submodels"])]]


if __name__ == "__main__":
    warnings.filterwarnings("ignore")
    for order_, file_ in ORDERS.items():
        write(order_, order(order_, file_))
    write("modules", json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")) if len(sys.argv) > 1 else modules())
