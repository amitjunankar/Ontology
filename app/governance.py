"""
Governance & Approval Workflow Engine.
Handles creating, updating, deleting, and approving Concepts, Mapped Tables/Views,
NL/SQL Examples, and Business Rules while keeping both the hierarchical tree (`roots`)
and flat glossary (`flat_concepts`) synchronized.
"""
from datetime import datetime, timezone
import re
import uuid
from typing import Callable, List, Optional

from app.models import (
    ConceptKPIs,
    ConceptNode,
    GovernedItem,
    ItemCategory,
    OntologyGraphResponse,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _slugify(label: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", label.title())
    return cleaned or f"Concept{uuid.uuid4().hex[:6]}"


class GovernanceService:
    """Stateless mutation helpers operating on an OntologyGraphResponse."""

    @staticmethod
    def _sync_node_lists(node: ConceptNode) -> None:
        """Keeps legacy string lists and KPI counts aligned with governed item lists."""
        node.tables = [item.value for item in node.table_items]
        node.nl2sql_examples = [item.value for item in node.nl2sql_items]
        node.business_rules = [item.value for item in node.rule_items]
        node.kpis.tables_views = len(node.table_items)
        node.kpis.nl2sql_examples = len(node.nl2sql_items)
        node.kpis.business_rules = len(node.rule_items)
        node.kpis.relevant_docs = len(node.relevant_docs)

    @staticmethod
    def _hydrate_node(node: ConceptNode, ts: str) -> None:
        """Populates GovernedItem collections from plain string lists after RDF/YAML parsing."""
        if not node.updated_at:
            node.updated_at = ts
        if node.approval_status == "Approved" and not node.approved_at:
            node.approved_by = node.approved_by or "Ontology Import"
            node.approved_at = ts

        if not node.table_items and node.tables:
            node.table_items = [
                GovernedItem(
                    id=f"tbl_{uuid.uuid4().hex[:8]}",
                    value=val,
                    status="Approved",
                    updated_by="Ontology Import",
                    updated_at=ts,
                    approved_by="Ontology Import",
                    approved_at=ts,
                )
                for val in node.tables
            ]
        if not node.nl2sql_items and node.nl2sql_examples:
            node.nl2sql_items = [
                GovernedItem(
                    id=f"sql_{uuid.uuid4().hex[:8]}",
                    value=val,
                    status="Approved",
                    updated_by="Ontology Import",
                    updated_at=ts,
                    approved_by="Ontology Import",
                    approved_at=ts,
                )
                for val in node.nl2sql_examples
            ]
        if not node.rule_items and node.business_rules:
            node.rule_items = [
                GovernedItem(
                    id=f"rul_{uuid.uuid4().hex[:8]}",
                    value=val,
                    status="Approved",
                    updated_by="Ontology Import",
                    updated_at=ts,
                    approved_by="Ontology Import",
                    approved_at=ts,
                )
                for val in node.business_rules
            ]
        GovernanceService._sync_node_lists(node)

    @classmethod
    def hydrate_graph(cls, graph: OntologyGraphResponse) -> OntologyGraphResponse:
        """Hydrates every node in flat_concepts and mirrors exact item IDs into roots."""
        ts = _now_iso()
        by_id = {}
        for node in graph.flat_concepts:
            cls._hydrate_node(node, ts)
            by_id[node.id] = node

        def mirror_tree(nodes: List[ConceptNode]) -> None:
            for n in nodes:
                src = by_id.get(n.id)
                if src:
                    n.approval_status = src.approval_status
                    n.updated_by = src.updated_by
                    n.updated_at = src.updated_at
                    n.approved_by = src.approved_by
                    n.approved_at = src.approved_at
                    n.table_items = [i.model_copy(deep=True) for i in src.table_items]
                    n.nl2sql_items = [i.model_copy(deep=True) for i in src.nl2sql_items]
                    n.rule_items = [i.model_copy(deep=True) for i in src.rule_items]
                    cls._sync_node_lists(n)
                mirror_tree(n.children)

        mirror_tree(graph.roots)
        return graph

    @classmethod
    def _mutate_concept_everywhere(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        mutator: Callable[[ConceptNode], None],
    ) -> ConceptNode:
        """Applies a mutation to the concept in flat_concepts and every occurrence in roots."""
        target = next((n for n in graph.flat_concepts if n.id == concept_id), None)
        if target is None:
            raise KeyError(f"Concept '{concept_id}' not found.")

        mutator(target)
        cls._sync_node_lists(target)

        def update_tree(nodes: List[ConceptNode]) -> None:
            for n in nodes:
                if n.id == concept_id:
                    mutator(n)
                    cls._sync_node_lists(n)
                update_tree(n.children)

        update_tree(graph.roots)
        return target

    @staticmethod
    def _get_item_list(node: ConceptNode, category: ItemCategory) -> List[GovernedItem]:
        if category == "tables":
            return node.table_items
        if category == "nl2sql":
            return node.nl2sql_items
        if category == "rules":
            return node.rule_items
        raise ValueError(f"Unsupported category: {category}")

    # --- Concept Operations ---

    @classmethod
    def add_concept(
        cls,
        graph: OntologyGraphResponse,
        label: str,
        description: str,
        parent_id: Optional[str],
        author: str,
    ) -> ConceptNode:
        ts = _now_iso()
        base_id = _slugify(label)
        existing_ids = {n.id for n in graph.flat_concepts}
        concept_id = base_id
        suffix = 2
        while concept_id in existing_ids:
            concept_id = f"{base_id}{suffix}"
            suffix += 1

        parent_labels: List[str] = []
        own_descriptions: List[str] = []
        if parent_id:
            parent_node = next((n for n in graph.flat_concepts if n.id == parent_id), None)
            if parent_node is None:
                raise KeyError(f"Parent concept '{parent_id}' not found.")
            parent_labels.append(parent_node.label)
            own_descriptions.append(f"{label.strip()} is a kind of {parent_node.label}.")

        new_node = ConceptNode(
            id=concept_id,
            uri=f"urn:enterprise:concept:{concept_id}",
            label=label.strip(),
            description=description.strip() or "No business description provided.",
            approval_status="Draft",
            updated_by=author.strip(),
            updated_at=ts,
            kpis=ConceptKPIs(),
            own_descriptions=own_descriptions,
            parent_labels=parent_labels,
        )

        graph.flat_concepts.append(new_node)
        graph.flat_concepts.sort(key=lambda x: x.label.lower())
        graph.total_concepts = len(graph.flat_concepts)

        if parent_id:
            def attach_to_parent(nodes: List[ConceptNode]) -> None:
                for n in nodes:
                    if n.id == parent_id:
                        n.children.append(new_node.model_copy(deep=True))
                        n.children.sort(key=lambda x: x.label.lower())
                    attach_to_parent(n.children)

            attach_to_parent(graph.roots)
        else:
            graph.roots.append(new_node.model_copy(deep=True))
            graph.roots.sort(key=lambda x: x.label.lower())

        return new_node

    @classmethod
    def update_concept(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        label: str,
        description: str,
        author: str,
    ) -> ConceptNode:
        ts = _now_iso()

        def mutate(node: ConceptNode) -> None:
            node.label = label.strip()
            node.description = description.strip() or "No business description provided."
            node.approval_status = "Draft"
            node.updated_by = author.strip()
            node.updated_at = ts
            node.approved_by = None
            node.approved_at = None

        updated = cls._mutate_concept_everywhere(graph, concept_id, mutate)
        graph.flat_concepts.sort(key=lambda x: x.label.lower())
        return updated

    @classmethod
    def approve_concept(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        approver: str,
        approve_items: bool = False,
    ) -> ConceptNode:
        ts = _now_iso()

        def mutate(node: ConceptNode) -> None:
            node.approval_status = "Approved"
            node.approved_by = approver.strip()
            node.approved_at = ts
            if approve_items:
                for item in (*node.table_items, *node.nl2sql_items, *node.rule_items):
                    if item.status != "Approved":
                        item.status = "Approved"
                        item.approved_by = approver.strip()
                        item.approved_at = ts

        return cls._mutate_concept_everywhere(graph, concept_id, mutate)

    # --- Item Operations (Mapped Tables/Views, NL/SQL Examples, Business Rules) ---

    @classmethod
    def add_item(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        category: ItemCategory,
        value: str,
        author: str,
    ) -> ConceptNode:
        ts = _now_iso()
        prefix = {"tables": "tbl", "nl2sql": "sql", "rules": "rul"}[category]
        item_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
        new_item = GovernedItem(
            id=item_id,
            value=value.strip(),
            status="Draft",
            updated_by=author.strip(),
            updated_at=ts,
        )

        def mutate(node: ConceptNode) -> None:
            cls._get_item_list(node, category).append(new_item.model_copy(deep=True))

        return cls._mutate_concept_everywhere(graph, concept_id, mutate)

    @classmethod
    def update_item(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        category: ItemCategory,
        item_id: str,
        value: str,
        author: str,
    ) -> ConceptNode:
        ts = _now_iso()

        def mutate(node: ConceptNode) -> None:
            items = cls._get_item_list(node, category)
            target = next((i for i in items if i.id == item_id), None)
            if target is None:
                raise KeyError(f"Item '{item_id}' not found in '{category}'.")
            target.value = value.strip()
            target.status = "Draft"
            target.updated_by = author.strip()
            target.updated_at = ts
            target.approved_by = None
            target.approved_at = None

        return cls._mutate_concept_everywhere(graph, concept_id, mutate)

    @classmethod
    def approve_item(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        category: ItemCategory,
        item_id: str,
        approver: str,
    ) -> ConceptNode:
        ts = _now_iso()

        def mutate(node: ConceptNode) -> None:
            items = cls._get_item_list(node, category)
            target = next((i for i in items if i.id == item_id), None)
            if target is None:
                raise KeyError(f"Item '{item_id}' not found in '{category}'.")
            target.status = "Approved"
            target.approved_by = approver.strip()
            target.approved_at = ts

        return cls._mutate_concept_everywhere(graph, concept_id, mutate)

    @classmethod
    def delete_item(
        cls,
        graph: OntologyGraphResponse,
        concept_id: str,
        category: ItemCategory,
        item_id: str,
    ) -> ConceptNode:
        def mutate(node: ConceptNode) -> None:
            items = cls._get_item_list(node, category)
            idx = next((idx for idx, i in enumerate(items) if i.id == item_id), None)
            if idx is None:
                raise KeyError(f"Item '{item_id}' not found in '{category}'.")
            items.pop(idx)

        return cls._mutate_concept_everywhere(graph, concept_id, mutate)
