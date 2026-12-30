"""A cartridge taken from its nest onto a shuttle and from there into the other nest: a product for trying the two robots
and the table with the agents before the modules between them are measured (30 Dec 2026). Two steps, Loading and Unloading;
nothing is done to the cartridge. Its AAS as JSON, to publish:

    python cell/examples/products/cartridge_transfer.py > CartridgeTransfer.json
"""
from __future__ import annotations

import sys
from pathlib import Path

from aas_model.constants import BASE_URL
from aas_model.product_template import BillOfMaterial, PartQuantity, PartQuantityUnit, Product, ProductEntry, ProductPart, plan_id
from aas_model.submodel_templates.product import process_parameters as pp, production_sequence as ps
from aas_pydantic import Capability, Qualifier
from aas_pydantic.submodel_templates import capability_description as cd
from aas_pydantic.submodel_templates.hierarchical_structures import ArcheType

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
from products.cartridge_3ml import CAPABILITY, MEANS, REQUIRED, cartridge_3ml, reference, unit      # noqa: E402

AAS_ID = f"{BASE_URL}/aas/CartridgeTransfer"
PROCESSES = f"{AAS_ID}/submodels/ProcessParameters"
CAPABILITIES = f"{AAS_ID}/submodels/CapabilityDescription"
STEPS = {"Loading": "The cartridge from its nest onto the shuttle", "Unloading": "The cartridge off the shuttle into the other nest"}


def _process(name: str, says: str) -> pp.Process:
    return pp.Process(
        id_short=name, ProcessId=pp.ProcessId(value=name), ProcessName=pp.ProcessName(value=name),
        ProcessDescription=pp.ProcessDescription(value={"en": says}), PlannedProcessTime=pp.PlannedProcessTime(value="PT20S"),
        ProductParameters=pp.ProductParameters(Parameter={
            "ContainerType": pp.Parameter(id_short="ContainerType", semantic_id=f"{MEANS}/ContainerType", value="cartridge"),
            "GraspDiameter": pp.Parameter(id_short="GraspDiameter", semantic_id=f"{MEANS}/GraspDiameter", value="11.6",
                                          value_type="xs:double", qualifiers=unit("mm"))}),
        ProcessParameters=pp.ProcessParameterGroup(), ResourceParameters=pp.ResourceParameters(), ProcessBoM=pp.ProcessBoM(),
        RequiredCapability=pp.RequiredCapability(value=reference(
            ("Submodel", CAPABILITIES), ("SubmodelElementCollection", "RequiredCapabilities"),
            ("SubmodelElementCollection", name), ("Capability", "Capability"))))


def _required(name: str) -> cd.CapabilityContainer:
    def value(means, **has):
        return cd.PropertyContainer(id_short=means, PropertyProperty={"Value": cd.PropertyProperty(
            id_short="Value", display_name={"en": means}, supplemental_semantic_ids=[f"{MEANS}/{means}"], **has)})
    return cd.CapabilityContainer(
        id_short=name,
        Capability=Capability(id_short="Capability", semantic_id=CAPABILITY, supplemental_semantic_ids=[f"{MEANS}/{name}"],
                              display_name={"en": name},
                              qualifiers=[Qualifier(type_="CapabilityRoleQualifier/Required", value="true", semantic_id=REQUIRED,
                                                    kind="ConceptQualifier")]),
        PropertySet={"PropertySet": cd.PropertySet(PropertyContainer={
            "ContainerType": value("ContainerType", value="cartridge"),
            "GraspDiameter": value("GraspDiameter", value="11.6", value_type="xs:double", qualifiers=unit("mm"))})})


def _step(n: int, name: str) -> ps.Step:
    return ps.Step(
        id_short=f"Step_{n:04d}", NodeId=ps.NodeId(value=name), Kind=ps.Kind(value="step"), Name=ps.Name(value=name),
        Order=ps.Order(value=str(n)), ProcessOwner=ps.ProcessOwner(value=reference(("AssetAdministrationShell", AAS_ID))),
        ProcessReference=ps.ProcessReference(value=reference(
            ("Submodel", PROCESSES), ("SubmodelElementCollection", "Processes"), ("SubmodelElementCollection", name))),
        RequiredCapabilities=ps.RequiredCapabilities(RequiredCapability={name: ps.RequiredCapability(id_short=name, value=reference(
            ("Submodel", CAPABILITIES), ("SubmodelElementCollection", "RequiredCapabilities"),
            ("SubmodelElementCollection", name), ("Capability", "Capability")))}))


def cartridge_transfer() -> Product:
    plate = cartridge_3ml().nameplate
    return Product(
        id_short="CartridgeTransfer", id=AAS_ID, description="A cartridge from one nest to the other over the table: a test",
        display_name={"en": "Cartridge, transfer only"}, nameplate=plate.model_copy(update={
            "ProductTypeId": type(plate.ProductTypeId)(value=AAS_ID), "OrderCodeOfProduct": type(plate.OrderCodeOfProduct)(value="CARTRIDGE-TRANSFER"),
            "ModelNameOfProduct": type(plate.ModelNameOfProduct)(value={"en": "Cartridge, transfer only"})}),
        hierarchical_structures=BillOfMaterial(
            id_short="HierarchicalStructures", ArcheType=ArcheType(value="OneDown"),
            EntryNode=ProductEntry(display_name={"en": "Cartridge"}, global_asset_id=AAS_ID, Node={"Cartridge": ProductPart(
                id_short="Cartridge", display_name={"en": "Glass cartridge 3 mL"}, Quantity=PartQuantity(value="1.0"),
                QuantityUnit=PartQuantityUnit(value="piece"))})),
        process_parameters=pp.ProcessParameters(id_short="ProcessParameters", Processes=pp.Processes(
            Process={n: _process(n, says) for n, says in STEPS.items()})),
        capability_description=cd.CapabilityDescription(id_short="CapabilityDescription", CapabilitySet={
            "RequiredCapabilities": cd.CapabilitySet(id_short="RequiredCapabilities",
                                                     CapabilityContainer={n: _required(n) for n in STEPS})}),
        production_sequence=ps.ProductionSequence(
            id_short="ProductionSequence", id=plan_id(AAS_ID), PlanSchema=ps.PlanSchema(value="production-sequence/2.0"),
            Revision=ps.Revision(value="1"), SequenceId=ps.SequenceId(value="product"), Name=ps.Name(value="Cartridge transfer"),
            Role=ps.Role(value="Primary"), Subject=ps.Subject(value=reference(("AssetAdministrationShell", AAS_ID))),
            Steps=ps.Steps(Step={f"Step_{n:04d}": _step(n, name) for n, name in enumerate(STEPS)})))


if __name__ == "__main__":
    import json
    from example_line import inject_ids, model
    asset = cartridge_transfer()
    inject_ids(asset)
    print(json.dumps(model.environment(asset), indent=1))
