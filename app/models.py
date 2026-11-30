"""
Pydantic data models.
Defines strict, self-documenting JSON contracts between the Python backend and the web UI,
including governance & approval metadata for concepts, mapped tables, NL/SQL examples, and business rules.
"""
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


ApprovalStatus = Literal["Draft", "Approved"]
ItemCategory = Literal["tables", "nl2sql", "rules"]


class GovernedItem(BaseModel):
    """Represents a single governable asset (Table/View, NL/SQL Example, or Business Rule)."""
    id: str
    value: str
    status: ApprovalStatus = "Approved"
    updated_by: str = "System"
    updated_at: str = ""
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None


class ConceptKPIs(BaseModel):
    """Aggregated counts displayed in the 2x2 badge grid on each card."""
    tables_views: int = 0
    nl2sql_examples: int = 0
    relevant_docs: int = 0
    business_rules: int = 0


class ConceptProperty(BaseModel):
    """Represents an OWL ObjectProperty or DatatypeProperty attached to a class."""
    label: str
    prop_type: str  # "Object Property" or "Data Property"
    target: str


class GlobalProperty(BaseModel):
    """Represents a top-level OWL ObjectProperty or DatatypeProperty across the ontology."""
    id: str
    uri: str
    label: str
    prop_type: str  # "Object Property" or "Data Property"
    domain: str
    range: str
    description: str


class InheritedDescriptionGroup(BaseModel):
    """Verbalized OWL restrictions inherited from a specific ancestor class."""
    ancestor_id: str
    ancestor_label: str
    descriptions: List[str] = Field(default_factory=list)


class ConceptNode(BaseModel):
    """Represents a single business concept card and its nested child concepts."""
    id: str
    uri: str
    label: str
    description: str
    approval_status: ApprovalStatus = "Approved"
    updated_by: str = "System"
    updated_at: str = ""
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    kpis: ConceptKPIs
    tables: List[str] = Field(default_factory=list)
    nl2sql_examples: List[str] = Field(default_factory=list)
    relevant_docs: List[str] = Field(default_factory=list)
    business_rules: List[str] = Field(default_factory=list)
    table_items: List[GovernedItem] = Field(default_factory=list)
    nl2sql_items: List[GovernedItem] = Field(default_factory=list)
    rule_items: List[GovernedItem] = Field(default_factory=list)
    properties: List[ConceptProperty] = Field(default_factory=list)
    own_descriptions: List[str] = Field(default_factory=list)
    inherited_descriptions: List[InheritedDescriptionGroup] = Field(default_factory=list)
    parent_labels: List[str] = Field(default_factory=list)
    children: List["ConceptNode"] = Field(default_factory=list)


ConceptNode.model_rebuild()


class OntologyGraphResponse(BaseModel):
    """Top-level API payload containing tree hierarchy, flat glossary, and global properties."""
    ontology_name: str
    total_concepts: int
    roots: List[ConceptNode]
    flat_concepts: List[ConceptNode]
    object_properties: List[GlobalProperty] = Field(default_factory=list)
    data_properties: List[GlobalProperty] = Field(default_factory=list)


# --- Governance Request Payloads ---

class ConceptCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    parent_id: Optional[str] = None
    author: str = Field(default="Business Steward", min_length=1, max_length=100)


class ConceptUpdateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    author: str = Field(default="Business Steward", min_length=1, max_length=100)


class ApprovalRequest(BaseModel):
    approver: str = Field(default="Data Governance Lead", min_length=1, max_length=100)
    approve_items: bool = False


class ItemUpsertRequest(BaseModel):
    value: str = Field(..., min_length=1, max_length=2000)
    author: str = Field(default="Business Steward", min_length=1, max_length=100)
