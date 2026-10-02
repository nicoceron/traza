"""Private buyer intent; declarations do not establish a source classification match."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

BuyerChannel = Literal["public_institutions", "private_businesses", "households"]


class IndustryUnknown(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["unknown"]


class IndustryDeclaration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["declared"]
    scheme: Literal["CIIU", "ISIC"]
    version: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$")]
    code: Annotated[str, Field(pattern=r"^[0-9]{4}$")]


BuyerIndustry = Annotated[IndustryUnknown | IndustryDeclaration, Field(discriminator="status")]


class BuyerCommercialContext(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["buyer-intent/1"]
    buyer_channel: BuyerChannel
    buyer_industry: BuyerIndustry
