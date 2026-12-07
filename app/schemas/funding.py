"""Contrats du catalogue, sans modification du moteur de paiement."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Code = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$"),
]
CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]
OrganizationName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: CategoryName


class CategoryCreate(CategoryUpdate):
    code: Code


class OrganizationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: OrganizationName
    category_id: int = Field(gt=0)
    phone: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=254)
    address: str | None = Field(default=None, max_length=255)
    contact_name: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=4000)


class OrganizationCreate(OrganizationUpdate):
    code: Code


class FundingStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class CategoryResponse(CategoryCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    active: bool
    created_at: datetime
    updated_at: datetime


class OrganizationResponse(OrganizationCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    category_name: str | None = None
    active: bool
    created_at: datetime
    updated_at: datetime


class CategoryPage(BaseModel):
    items: list[CategoryResponse]
    total: int
    page: int
    size: int


class OrganizationPage(BaseModel):
    items: list[OrganizationResponse]
    total: int
    page: int
    size: int


class FundingOption(BaseModel):
    id: int
    name: str
    category_name: str


class FundingOptionPage(BaseModel):
    items: list[FundingOption]
    total: int
    page: int
    size: int
