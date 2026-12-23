"""The aluminium crimp seal of the flip-off seal (``flip_off_seal.py``): a part with an AAS of its own,
its nameplate only.
"""
from __future__ import annotations

from aas_model.constants import BASE_URL
from aas_model.product_template import Product
from aas_pydantic.submodel_templates.nameplate import (
    AddressInformation, CityName, CountryOfOrigin, ManufacturerName, ModelNameOfProduct, Nameplate,
    CountryCode, OrderCodeOfProduct, StreetName, StreetNo, ProductTypeId, PostalCode,
)

AAS_ID = f"{BASE_URL}/aas/AluminiumSeal"
ASSET_ID = f"{BASE_URL}/assets/AluminiumSeal13mm"


def aluminium_seal() -> Product:
    return Product(
        id_short="AluminiumSeal", id=AAS_ID,
        description="A 13 mm aluminium crimp seal",
        display_name={"en": "Aluminium seal 13 mm"},
        nameplate=Nameplate(
            id_short="Nameplate",
            ProductTypeId=ProductTypeId(value=ASSET_ID),
            ManufacturerName=ManufacturerName(value={"en": "Demo seal supplier"}),
            ModelNameOfProduct=ModelNameOfProduct(value={"en": "Aluminium crimp seal 13 mm"}),
            AddressInformation=AddressInformation(
                StreetName=StreetName(value={"en": "Demo street"}), StreetNo=StreetNo(value="3"),
                PostalCode=PostalCode(value="9220"),
                CityName=CityName(value={"en": "Aalborg Øst"}), CountryCode=CountryCode(value="DK")),
            OrderCodeOfProduct=OrderCodeOfProduct(value="ALS-13"),
            CountryOfOrigin=CountryOfOrigin(value="DE"),
        ),
    )
