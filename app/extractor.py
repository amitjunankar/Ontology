from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS, XSD

from app.ontology_service import (
    DOMAIN_FIBO_ANCHORS,
    ENT,
    ENTERPRISE_FILE,
    FIBO_FILE,
    PROV,
    STG,
    STAGING_FILE,
    load_graph,
    save_graph,
)

DOMAIN_KEYWORDS: dict[str, list[str]] = {
    "LOAN": ["loan", "mortgage", "forborne", "forbearance", "ltv", "dti", "collateral", "drawdown", "borrower", "obligor", "npa"],
    "SEC": ["bond", "equity", "security", "securities", "issuance", "haircut", "coupon", "isin", "position"],
    "DER": ["swap", "option", "future", "derivative", "isda", "csa", "margin", "xva", "hedge", "notional"],
    "MD/IND": ["sofr", "euribor", "benchmark", "yield curve", "fx rate", "quote", "stale price", "index", "indicator"],
    "CAE": ["dividend", "merger", "split", "corporate action", "election", "rights issue", "ex-date"],
    "RISK": ["risk", "rwa", "basel", "bcbs", "exposure", "limit", "ifrs", "ccf", "rating", "default", "pd", "lgd"],
    "FBC": ["account", "deposit", "payment", "settlement", "fee", "dormancy", "ledger", "checking", "savings", "facility"],
    "FND/BE": ["customer", "legal entity", "party", "ubo", "beneficial owner", "jurisdiction", "kyc", "ownership", "control"],
}


def _to_pascal_id(label: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", label)
    return "".join(t.capitalize() for t in tokens) or "UnnamedConcept"


def route_domain(text: str, space_hint: str = "") -> tuple[str, str]:
    combined = f"{space_hint} {text}".lower()
    scores: dict[str, int] = {}
    for domain, kws in DOMAIN_KEYWORDS.items():
        scores[domain] = sum(1 for kw in kws if kw in combined)
    best_domain = max(scores, key=lambda d: scores[d])
    if scores[best_domain] == 0:
        space_upper = space_hint.strip().upper()
        best_domain = space_upper if space_upper in DOMAIN_FIBO_ANCHORS else "RISK"
    return best_domain, DOMAIN_FIBO_ANCHORS[best_domain]


def _tokenize(text: str) -> set[str]:
    stop = {"a", "an", "the", "of", "for", "to", "in", "on", "by", "with", "is", "are", "that", "which", "or", "and"}
    return {w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in stop}


def _existing_glossary_entries() -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for path, tier in [(FIBO_FILE, "FIBO"), (ENTERPRISE_FILE, "TIER1_OWL"), (STAGING_FILE, "TIER2_SKOS")]:
        g = load_graph(path)
        type_cls = SKOS.Concept if tier == "TIER2_SKOS" else OWL.Class
        label_pred = SKOS.prefLabel if tier == "TIER2_SKOS" else RDFS.label
        for s in g.subjects(RDF.type, type_cls):
            label = str(g.value(s, label_pred) or "")
            defn = str(g.value(s, SKOS.definition) or "")
            alts = [str(a) for a in g.objects(s, SKOS.altLabel)]
            entries.append(
                {
                    "uri": str(s),
                    "tier": tier,
                    "label": label,
                    "altLabels": ", ".join(alts),
                    "definition": defn,
                }
            )
    return entries


def detect_conflicts(label: str, definition: str, existing: list[dict[str, str]]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    norm_label = label.strip().lower()
    def_tokens = _tokenize(definition)

    for item in existing:
        existing_label = item["label"].strip().lower()
        existing_alts = [a.strip().lower() for a in item["altLabels"].split(",") if a.strip()]
        if norm_label == existing_label:
            conflicts.append(
                {
                    "severity": "HIGH",
                    "type": "EXACT_LABEL_COLLISION",
                    "existingUri": item["uri"],
                    "existingTier": item["tier"],
                    "existingLabel": item["label"],
                    "detail": f"Exact term collision with {item['tier']} concept '{item['label']}'.",
                }
            )
            continue
        if norm_label in existing_alts:
            conflicts.append(
                {
                    "severity": "MEDIUM",
                    "type": "SYNONYM_COLLISION",
                    "existingUri": item["uri"],
                    "existingTier": item["tier"],
                    "existingLabel": item["label"],
                    "detail": f"Matches existing altLabel on {item['tier']} concept '{item['label']}'.",
                }
            )
            continue

        existing_tokens = _tokenize(item["definition"])
        if def_tokens and existing_tokens:
            overlap = len(def_tokens & existing_tokens) / len(def_tokens | existing_tokens)
            if overlap >= 0.45:
                conflicts.append(
                    {
                        "severity": "MEDIUM",
                        "type": "SEMANTIC_DEFINITION_OVERLAP",
                        "existingUri": item["uri"],
                        "existingTier": item["tier"],
                        "existingLabel": item["label"],
                        "detail": f"High definition similarity ({overlap:.0%}) with {item['tier']} concept '{item['label']}'.",
                    }
                )
    return conflicts


def parse_confluence_text(raw_text: str) -> list[dict[str, Any]]:
    """
    Parses structured Confluence/policy text into candidate concepts.
    Supports:
      - 'Term (aka Alt1, Alt2): Definition...'
      - '**Term**: Definition...'
      - '### Term' followed by paragraph text
      - Fallback sentence-level extraction if unstructured
    """
    candidates: list[dict[str, Any]] = []
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    i = 0
    while i < len(lines):
        line = lines[i]
        # Pattern 1: Markdown heading followed by definition line
        if line.startswith("#") and i + 1 < len(lines) and not lines[i + 1].startswith("#"):
            raw_term = line.lstrip("#").strip()
            definition = lines[i + 1].strip()
            candidates.append(_build_candidate_dict(raw_term, definition))
            i += 2
            continue

        # Pattern 2: Bullet or plain "Term: Definition"
        cleaned = re.sub(r"^[-*•]\s+", "", line)
        cleaned = cleaned.replace("**", "")
        if ":" in cleaned:
            left, right = cleaned.split(":", 1)
            left = left.strip()
            right = right.strip()
            if 2 <= len(left) <= 80 and len(right) >= 10:
                candidates.append(_build_candidate_dict(left, right))
                i += 1
                continue

        i += 1

    # Fallback if user pasted plain prose without headings or colons
    if not candidates and raw_text.strip():
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_text.strip()) if len(s.strip()) > 20]
        for idx, sent in enumerate(sentences[:3], start=1):
            m = re.match(r"^([A-Z][A-Za-z0-9\s/-]{2,50}?)\s+(?:is defined as|refers to|means|is a|is an)\s+(.+)$", sent)
            if m:
                candidates.append(_build_candidate_dict(m.group(1).strip(), m.group(2).strip()))
            else:
                candidates.append(_build_candidate_dict(f"Policy Concept {idx}", sent))

    return candidates


def _build_candidate_dict(raw_term: str, definition: str) -> dict[str, Any]:
    alt_labels: list[str] = []
    m = re.search(r"\((?:aka|synonyms?:?|also known as)\s+([^)]+)\)", raw_term, flags=re.IGNORECASE)
    if m:
        alt_labels = [a.strip() for a in m.group(1).split(",") if a.strip()]
        term = raw_term[: m.start()].strip()
    else:
        term = raw_term.strip()
    return {"prefLabel": term, "altLabels": alt_labels, "definition": definition}


def extract_and_stage(
    raw_text: str,
    confluence_url: str,
    confluence_space: str,
    page_version: str = "1",
    elmd_gap_flag: bool = True,
    write_to_staging: bool = True,
) -> dict[str, Any]:
    parsed = parse_confluence_text(raw_text)
    existing = _existing_glossary_entries()
    stg_g = load_graph(STAGING_FILE)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    results: list[dict[str, Any]] = []
    for item in parsed:
        label = item["prefLabel"]
        definition = item["definition"]
        alt_labels = item["altLabels"]
        domain, fibo_anchor = route_domain(f"{label} {definition}", confluence_space)
        conflicts = detect_conflicts(label, definition, existing)
        local_id = _to_pascal_id(label)
        concept_uri = STG[local_id]

        if write_to_staging:
            stg_g.remove((concept_uri, None, None))
            stg_g.add((concept_uri, RDF.type, SKOS.Concept))
            stg_g.add((concept_uri, SKOS.prefLabel, Literal(label, lang="en")))
            for alt in alt_labels:
                stg_g.add((concept_uri, SKOS.altLabel, Literal(alt, lang="en")))
            stg_g.add((concept_uri, SKOS.definition, Literal(definition, lang="en")))
            stg_g.add((concept_uri, SKOS.broadMatch, URIRef(fibo_anchor)))
            if confluence_url.startswith(("http://", "https://")):
                stg_g.add((concept_uri, DCTERMS.source, URIRef(confluence_url)))
            else:
                stg_g.add((concept_uri, DCTERMS.source, Literal(confluence_url)))
            stg_g.add(
                (
                    concept_uri,
                    PROV.wasDerivedFrom,
                    Literal(f"Confluence Space: {confluence_space} | v{page_version}"),
                )
            )
            stg_g.add((concept_uri, PROV.generatedAtTime, Literal(now_iso, datatype=XSD.dateTime)))
            stg_g.add((concept_uri, ENT.targetDomain, Literal(domain)))
            stg_g.add((concept_uri, ENT.lifecycleStatus, Literal("CANDIDATE")))
            stg_g.add((concept_uri, ENT.elmdGapFlag, Literal(elmd_gap_flag, datatype=XSD.boolean)))

        results.append(
            {
                "uri": str(concept_uri),
                "localId": local_id,
                "prefLabel": label,
                "altLabels": alt_labels,
                "definition": definition,
                "targetDomain": domain,
                "broadMatch": fibo_anchor,
                "elmdGapFlag": elmd_gap_flag,
                "conflicts": conflicts,
                "staged": write_to_staging,
            }
        )

    if write_to_staging and results:
        save_graph(stg_g, STAGING_FILE)

    return {"extractedCount": len(results), "concepts": results}