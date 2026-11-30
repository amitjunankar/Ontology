"""
FastAPI Entrypoint.
Serves the HTML interface, exposes the active graph, handles multi-file TTL/OWL and
Apache Ossie YAML uploads, and provides governance endpoints to add, update, delete,
and approve Concepts, Mapped Tables/Views, NL/SQL Examples, and Business Rules.
"""
from typing import List, Tuple
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import DEFAULT_ONTOLOGY_PATH, TEMPLATES_DIR
from app.governance import GovernanceService
from app.models import (
    ApprovalRequest,
    ConceptCreateRequest,
    ConceptUpdateRequest,
    ItemCategory,
    ItemUpsertRequest,
    OntologyGraphResponse,
)
from app.ontology_parser import OntologyParser
from app.ossie_parser import OssieParser

app = FastAPI(title="FIBO & Apache Ossie Knowledge Graph Viewer")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

ACTIVE_GRAPH: OntologyGraphResponse = GovernanceService.hydrate_graph(
    OntologyParser(ttl_path=DEFAULT_ONTOLOGY_PATH).build_graph_response()
)


@app.get("/", response_class=HTMLResponse)
async def serve_ui(request: Request):
    """Renders the Oracle-inspired Business Knowledge Graph web interface."""
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/api/graph", response_model=OntologyGraphResponse)
async def get_ontology_graph():
    """Returns the currently loaded graph (FIBO TTL or Apache Ossie YAML)."""
    return ACTIVE_GRAPH


@app.post("/api/upload/ttl", response_model=OntologyGraphResponse)
async def upload_ttl_files(files: List[UploadFile] = File(...)):
    """Uploads and merges one or more .ttl / .owl / .rdf ontology files into a unified graph."""
    global ACTIVE_GRAPH
    if not files:
        raise HTTPException(status_code=400, detail="No TTL/OWL files provided.")

    parsed_inputs: List[Tuple[bytes, str]] = []
    filenames: List[str] = []

    for f in files:
        fname = f.filename or "ontology.ttl"
        lower = fname.lower()
        if lower.endswith(".ttl"):
            rdf_fmt = "turtle"
        elif lower.endswith((".owl", ".rdf")):
            rdf_fmt = "xml"
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file '{fname}' for TTL/OWL upload. Allowed: .ttl, .owl, .rdf.",
            )
        parsed_inputs.append((await f.read(), rdf_fmt))
        filenames.append(fname)

    title = (
        f"Ontology: {filenames[0]}"
        if len(filenames) == 1
        else f"Ontology ({len(filenames)} files): " + ", ".join(filenames[:2]) + (f" +{len(filenames) - 2} more" if len(filenames) > 2 else "")
    )

    try:
        parsed = OntologyParser(files=parsed_inputs, title=title).build_graph_response()
        ACTIVE_GRAPH = GovernanceService.hydrate_graph(parsed)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse TTL/OWL files: {exc}")

    return ACTIVE_GRAPH


@app.post("/api/upload/ossie", response_model=OntologyGraphResponse)
async def upload_ossie_files(files: List[UploadFile] = File(...)):
    """Uploads and merges one or more Apache Ossie .yaml / .yml semantic model files."""
    global ACTIVE_GRAPH
    if not files:
        raise HTTPException(status_code=400, detail="No Apache Ossie YAML files provided.")

    yaml_inputs: List[Tuple[str, bytes]] = []
    for f in files:
        fname = f.filename or "model.yaml"
        if not fname.lower().endswith((".yaml", ".yml")):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file '{fname}' for Apache Ossie upload. Allowed: .yaml, .yml.",
            )
        yaml_inputs.append((fname, await f.read()))

    try:
        parsed = OssieParser(yaml_files=yaml_inputs).build_graph_response()
        ACTIVE_GRAPH = GovernanceService.hydrate_graph(parsed)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse Apache Ossie YAML files: {exc}")

    return ACTIVE_GRAPH


@app.post("/api/upload", response_model=OntologyGraphResponse)
async def upload_file(file: UploadFile = File(...)):
    """Legacy single-file upload endpoint (auto-detects TTL/OWL vs Apache Ossie YAML)."""
    filename = (file.filename or "").lower()
    if filename.endswith((".yaml", ".yml")):
        return await upload_ossie_files([file])
    if filename.endswith((".ttl", ".owl", ".rdf")):
        return await upload_ttl_files([file])
    raise HTTPException(
        status_code=400,
        detail="Unsupported file type. Upload a .ttl, .owl, .rdf, or Apache Ossie .yaml/.yml file.",
    )


@app.post("/api/concepts", response_model=OntologyGraphResponse)
async def create_concept(payload: ConceptCreateRequest):
    """Adds a new Business Concept in Draft state."""
    try:
        GovernanceService.add_concept(
            ACTIVE_GRAPH,
            label=payload.label,
            description=payload.description,
            parent_id=payload.parent_id or None,
            author=payload.author,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.put("/api/concepts/{concept_id}", response_model=OntologyGraphResponse)
async def update_concept(concept_id: str, payload: ConceptUpdateRequest):
    """Updates an existing Business Concept and resets it to Draft for re-approval."""
    try:
        GovernanceService.update_concept(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            label=payload.label,
            description=payload.description,
            author=payload.author,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/concepts/{concept_id}/approve", response_model=OntologyGraphResponse)
async def approve_concept(concept_id: str, payload: ApprovalRequest):
    """Approves a Business Concept (and optionally all pending items inside it)."""
    try:
        GovernanceService.approve_concept(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            approver=payload.approver,
            approve_items=payload.approve_items,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/concepts/{concept_id}/items/{category}", response_model=OntologyGraphResponse)
async def add_concept_item(concept_id: str, category: ItemCategory, payload: ItemUpsertRequest):
    """Adds a Draft Mapped Table/View, NL/SQL Example, or Business Rule to a concept."""
    try:
        GovernanceService.add_item(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            category=category,
            value=payload.value,
            author=payload.author,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.put("/api/concepts/{concept_id}/items/{category}/{item_id}", response_model=OntologyGraphResponse)
async def update_concept_item(
    concept_id: str,
    category: ItemCategory,
    item_id: str,
    payload: ItemUpsertRequest,
):
    """Updates an item and resets its status to Draft for re-approval."""
    try:
        GovernanceService.update_item(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            category=category,
            item_id=item_id,
            value=payload.value,
            author=payload.author,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/concepts/{concept_id}/items/{category}/{item_id}/approve", response_model=OntologyGraphResponse)
async def approve_concept_item(
    concept_id: str,
    category: ItemCategory,
    item_id: str,
    payload: ApprovalRequest,
):
    """Approves an individual Mapped Table/View, NL/SQL Example, or Business Rule."""
    try:
        GovernanceService.approve_item(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            category=category,
            item_id=item_id,
            approver=payload.approver,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.delete("/api/concepts/{concept_id}/items/{category}/{item_id}", response_model=OntologyGraphResponse)
async def delete_concept_item(concept_id: str, category: ItemCategory, item_id: str):
    """Deletes an item from a concept."""
    try:
        GovernanceService.delete_item(
            ACTIVE_GRAPH,
            concept_id=concept_id,
            category=category,
            item_id=item_id,
        )
        return ACTIVE_GRAPH
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
