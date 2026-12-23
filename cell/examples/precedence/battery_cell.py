"""The cell type of the battery modules (``battery_module.py``): a part, one AAS for the type. The
modules count twelve of it in their bill of material; a cell's own instance AAS (its tested
capacity) is for later.
"""
from __future__ import annotations

from aas_model.constants import BASE_URL
from aas_model.product_template import Product
from aas_pydantic.submodel_templates.nameplate import (
    AddressInformation, CityName, CountryOfOrigin, ManufacturerName, ModelNameOfProduct, Nameplate,
    CountryCode, OrderCodeOfProduct, StreetName, StreetNo, ProductTypeId, PostalCode,
)

AAS_ID = f"{BASE_URL}/aas/Cell"
ASSET_ID = f"{BASE_URL}/assets/Cell/Prismatic60Ah"


def battery_cell() -> Product:
    return Product(
        id_short="Cell", id=AAS_ID,
        description="A prismatic lithium-ion cell, 60 Ah: the part the battery modules hold twelve of",
        display_name={"en": "Prismatic cell 60 Ah"},
        nameplate=Nameplate(
            id_short="Nameplate",
            ProductTypeId=ProductTypeId(value=ASSET_ID),
            ManufacturerName=ManufacturerName(value={"en": "Demo cell maker"}),
            ModelNameOfProduct=ModelNameOfProduct(value={"en": "Prismatic cell NMC 60 Ah"}),
            AddressInformation=AddressInformation(
                StreetName=StreetName(value={"en": "Demo street"}), StreetNo=StreetNo(value="2"),
                PostalCode=PostalCode(value="9220"),
                CityName=CityName(value={"en": "Aalborg Øst"}), CountryCode=CountryCode(value="DK")),
            OrderCodeOfProduct=OrderCodeOfProduct(value="CELL-60AH"),
            CountryOfOrigin=CountryOfOrigin(value="KR"),
        ),
    )
