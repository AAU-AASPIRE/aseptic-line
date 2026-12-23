"""The flip-off seal of the 2 mL vial (``vial_2ml.py``): a subassembly bought in. Its AAS has a
bill of material (the aluminium crimp seal, with an AAS of its own, and the plastic button) and no
Production Sequence: the supplier makes it, and the joint between seal and button is theirs.
"""
from __future__ import annotations

from aas_model.constants import BASE_URL
from aas_model.product_template import (
    BillOfMaterial, ProductPart, PartQuantity, PartQuantityUnit, Product, ProductEntry,
)
from aas_pydantic.submodel_templates.hierarchical_structures import ArcheType
from aas_pydantic.submodel_templates.nameplate import (
    AddressInformation, CityName, CountryOfOrigin, ManufacturerName, ModelNameOfProduct, Nameplate,
    CountryCode, OrderCodeOfProduct, StreetName, StreetNo, ProductTypeId, PostalCode,
)

from aluminium_seal import ASSET_ID as ALUMINIUM_SEAL

AAS_ID = f"{BASE_URL}/aas/FlipOffSeal"
ASSET_ID = f"{BASE_URL}/assets/FlipOffSeal13mm"


def flip_off_seal() -> Product:
    return Product(
        id_short="FlipOffSeal", id=AAS_ID,
        description="A 13 mm flip-off seal: an aluminium crimp seal with a plastic button, bought in",
        display_name={"en": "Flip-off seal 13 mm"},
        nameplate=Nameplate(
            id_short="Nameplate",
            ProductTypeId=ProductTypeId(value=ASSET_ID),
            ManufacturerName=ManufacturerName(value={"en": "Demo seal supplier"}),
            ModelNameOfProduct=ModelNameOfProduct(value={"en": "Flip-off seal 13 mm"}),
            AddressInformation=AddressInformation(
                StreetName=StreetName(value={"en": "Demo street"}), StreetNo=StreetNo(value="3"),
                PostalCode=PostalCode(value="9220"),
                CityName=CityName(value={"en": "Aalborg Øst"}), CountryCode=CountryCode(value="DK")),
            OrderCodeOfProduct=OrderCodeOfProduct(value="FOS-13"),
            CountryOfOrigin=CountryOfOrigin(value="DE"),
        ),
        hierarchical_structures=BillOfMaterial(
            id_short="HierarchicalStructures", ArcheType=ArcheType(value="OneDown"),
            EntryNode=ProductEntry(
                display_name={"en": "Flip-off seal 13 mm"}, global_asset_id=ASSET_ID,
                Node={
                    "AluminiumSeal": ProductPart(id_short="AluminiumSeal", entity_type="SelfManagedEntity",
                                                 global_asset_id=ALUMINIUM_SEAL, display_name={"en": "Aluminium crimp seal"},
                                                 Quantity=PartQuantity(value="1.0"), QuantityUnit=PartQuantityUnit(value="piece")),
                    "PlasticButton": ProductPart(id_short="PlasticButton", display_name={"en": "Plastic flip-off button"},
                                                 Quantity=PartQuantity(value="1.0"), QuantityUnit=PartQuantityUnit(value="piece")),
                },
            ),
        ),
    )
