"""
Core Semantic Parser Module.
Loads RDF/OWL files (from disk or uploaded bytes) via RDFLib, extracts class hierarchies,
attaches properties, verbalizes OWL Restrictions into Own & Inherited Descriptions
(FIBO OntoViewer style), and exposes global ObjectProperty and DatatypeProperty catalogs.
"""
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from rdflib import BNode, Graph, Literal, OWL, RDF, RDFS, SKOS, URIRef
from rdflib.collection import Collection

from app.config import BIZ
from app.models import (
    ConceptKPIs,
    ConceptNode,
    ConceptProperty,
    GlobalProperty,
    InheritedDescriptionGroup,
    OntologyGraphResponse,
)


class OntologyParser:
    def __init__(
        self,
        ttl_path: Optional[Path] = None,
        raw_bytes: Optional[bytes] = None,
        rdf_format: str = "turtle",
        files: Optional[List[Tuple[bytes, str]]] = None,
        title: str = "FIBO Enterprise Banking Knowledge Graph",
    ):
        self.title = title
        self.graph = Graph()
        if files:
            for file_bytes, fmt in files:
                self.graph.parse(data=file_bytes.decode("utf-8"), format=fmt)
        elif raw_bytes is not None:
            self.graph.parse(data=raw_bytes.decode("utf-8"), format=rdf_format)
        elif ttl_path is not None:
            self.graph.parse(str(ttl_path), format=rdf_format)
        else:
            raise ValueError("Provide ttl_path, raw_bytes, or files.")

    def _get_short_name(self, uri: URIRef) -> str:
        text = str(uri)
        if "#" in text:
            return text.split("#")[-1]
        return text.rstrip("/").split("/")[-1]

    def _get_label(self, node) -> str:
        if isinstance(node, URIRef):
            label = self.graph.value(node, RDFS.label) or self.graph.value(node, SKOS.prefLabel)
            return str(label) if label else self._get_short_name(node)
        if isinstance(node, Literal):
            return str(node)
        return "anonymous"

    def _get_description(self, uri: URIRef) -> str:
        desc = self.graph.value(uri, SKOS.definition) or self.graph.value(uri, RDFS.comment)
        return str(desc) if desc else "No business description provided."

    def _get_literals(self, subject: URIRef, predicate: URIRef) -> List[str]:
        return sorted([str(obj) for obj in self.graph.objects(subject, predicate)])

    @staticmethod
    def _format_cardinality_num(val) -> str:
        """Formats 0 -> 'zero', 1 -> 'one', 2+ -> digits (matching FIBO OntoViewer style)."""
        try:
            n = int(str(val))
            if n == 0:
                return "zero"
            if n == 1:
                return "one"
            return str(n)
        except (ValueError, TypeError):
            return str(val)

    def _is_restriction(self, node) -> bool:
        return (
            isinstance(node, BNode)
            and (
                (node, RDF.type, OWL.Restriction) in self.graph
                or self.graph.value(node, OWL.onProperty) is not None
            )
        )

    def _verbalize_restriction(self, bnode: BNode, depth: int = 0) -> Optional[str]:
        """Converts an owl:Restriction blank node into a readable English phrase."""
        if depth > 5:
            return None

        on_prop = self.graph.value(bnode, OWL.onProperty)
        if on_prop is None:
            return None
        prop_label = self._get_label(on_prop)

        some_val = self.graph.value(bnode, OWL.someValuesFrom)
        if some_val is not None:
            target = self._verbalize_expr(some_val, depth + 1)
            return f"{prop_label} some {target}"

        all_val = self.graph.value(bnode, OWL.allValuesFrom)
        if all_val is not None:
            target = self._verbalize_expr(all_val, depth + 1)
            return f"{prop_label} only {target}"

        has_val = self.graph.value(bnode, OWL.hasValue)
        if has_val is not None:
            target = self._get_label(has_val)
            return f"{prop_label} value {target}"

        target_node = self.graph.value(bnode, OWL.onClass) or self.graph.value(bnode, OWL.onDataRange)
        target_str = self._verbalize_expr(target_node, depth + 1) if target_node is not None else ""
        suffix = f" {target_str}" if target_str else ""

        min_q = self.graph.value(bnode, OWL.minQualifiedCardinality)
        if min_q is not None:
            return f"{prop_label} at least {self._format_cardinality_num(min_q)}{suffix}"

        max_q = self.graph.value(bnode, OWL.maxQualifiedCardinality)
        if max_q is not None:
            return f"{prop_label} at most {self._format_cardinality_num(max_q)}{suffix}"

        exact_q = self.graph.value(bnode, OWL.qualifiedCardinality)
        if exact_q is not None:
            return f"{prop_label} exactly {self._format_cardinality_num(exact_q)}{suffix}"

        min_c = self.graph.value(bnode, OWL.minCardinality)
        if min_c is not None:
            return f"{prop_label} at least {self._format_cardinality_num(min_c)}"

        max_c = self.graph.value(bnode, OWL.maxCardinality)
        if max_c is not None:
            return f"{prop_label} at most {self._format_cardinality_num(max_c)}"

        exact_c = self.graph.value(bnode, OWL.cardinality)
        if exact_c is not None:
            return f"{prop_label} exactly {self._format_cardinality_num(exact_c)}"

        return None

    def _verbalize_expr(self, node, depth: int = 0, top_level_that: bool = False) -> str:
        """Recursively verbalizes a named class, owl:Restriction, unionOf, intersectionOf, or complementOf."""
        if depth > 5:
            return "..."
        if isinstance(node, URIRef):
            return self._get_label(node)
        if isinstance(node, Literal):
            return str(node)
        if not isinstance(node, BNode):
            return str(node)

        if self._is_restriction(node):
            phrase = self._verbalize_restriction(node, depth)
            if phrase:
                return f"that {phrase}" if top_level_that else phrase

        union_head = self.graph.value(node, OWL.unionOf)
        if union_head is not None:
            parts = []
            for item in Collection(self.graph, union_head):
                v = self._verbalize_expr(item, depth + 1, top_level_that=top_level_that)
                if v:
                    parts.append(v)
            if parts:
                return " or ".join(parts)

        inter_head = self.graph.value(node, OWL.intersectionOf)
        if inter_head is not None:
            parts = []
            for item in Collection(self.graph, inter_head):
                v = self._verbalize_expr(item, depth + 1, top_level_that=top_level_that)
                if v:
                    parts.append(v)
            if parts:
                return " and ".join(parts)

        comp = self.graph.value(node, OWL.complementOf)
        if comp is not None:
            return f"not {self._verbalize_expr(comp, depth + 1)}"

        return "complex expression"

    def _extract_class_restrictions(self, cls_uri: URIRef) -> Tuple[List[str], List[str], List[ConceptProperty]]:
        """
        Extracts direct OWL verbalizations for a class:
        - own_sentences: full Own Descriptions (named parents + verbalized restrictions)
        - restriction_clauses: concise restriction clauses used when this class is an ancestor
        - restriction_props: properties discovered via owl:Restriction (for FIBO classes without rdfs:domain)
        """
        cls_label = self._get_label(cls_uri)
        own_sentences: List[str] = []
        restriction_clauses: List[str] = []
        restriction_props: List[ConceptProperty] = []
        seen_props: Set[Tuple[str, str]] = set()

        def collect_prop_from_bnode(bnode: BNode, depth: int = 0) -> None:
            if depth > 4 or not isinstance(bnode, BNode):
                return
            if self._is_restriction(bnode):
                on_prop = self.graph.value(bnode, OWL.onProperty)
                if isinstance(on_prop, URIRef):
                    is_data = (on_prop, RDF.type, OWL.DatatypeProperty) in self.graph
                    prop_type = "Data Property" if is_data else "Object Property"
                    target_node = (
                        self.graph.value(bnode, OWL.someValuesFrom)
                        or self.graph.value(bnode, OWL.allValuesFrom)
                        or self.graph.value(bnode, OWL.onClass)
                        or self.graph.value(bnode, OWL.onDataRange)
                        or self.graph.value(bnode, OWL.hasValue)
                    )
                    target = self._verbalize_expr(target_node, depth + 1) if target_node is not None else "Any"
                    p_label = self._get_label(on_prop)
                    if (p_label, target) not in seen_props:
                        seen_props.add((p_label, target))
                        restriction_props.append(
                            ConceptProperty(label=p_label, prop_type=prop_type, target=target)
                        )
                return

            for list_pred in (OWL.unionOf, OWL.intersectionOf):
                head = self.graph.value(bnode, list_pred)
                if head is not None:
                    for item in Collection(self.graph, head):
                        if isinstance(item, BNode):
                            collect_prop_from_bnode(item, depth + 1)

        # 1. Named superclasses -> "{Class} is a kind of {Parent}."
        named_parents = sorted(
            {
                self._get_label(p)
                for p in self.graph.objects(cls_uri, RDFS.subClassOf)
                if isinstance(p, URIRef) and p != OWL.Thing
            }
        )
        for p_label in named_parents:
            own_sentences.append(f"{cls_label} is a kind of {p_label}.")

        # 2. Anonymous restrictions / boolean axioms from subClassOf and equivalentClass
        axiom_nodes = list(self.graph.objects(cls_uri, RDFS.subClassOf)) + list(
            self.graph.objects(cls_uri, OWL.equivalentClass)
        )
        seen_clauses: Set[str] = set()
        for ax in axiom_nodes:
            if not isinstance(ax, BNode):
                continue
            collect_prop_from_bnode(ax)

            # Clause for inherited grouping (concise, without leading "that")
            concise = self._verbalize_expr(ax, top_level_that=False)
            if concise and concise != "complex expression" and concise not in seen_clauses:
                seen_clauses.add(concise)
                restriction_clauses.append(concise)

            # Full sentence for Own Descriptions (with "that ..." phrasing)
            full_expr = self._verbalize_expr(ax, top_level_that=True)
            if full_expr and full_expr != "complex expression":
                sentence = f"{cls_label} {full_expr}."
                if sentence not in own_sentences:
                    own_sentences.append(sentence)

        restriction_clauses.sort(key=str.lower)
        return own_sentences, restriction_clauses, restriction_props

    def _extract_properties(self, class_uri: URIRef, restriction_props: List[ConceptProperty]) -> List[ConceptProperty]:
        props: List[ConceptProperty] = []
        seen: Set[Tuple[str, str]] = set()

        for prop_uri in self.graph.subjects(RDFS.domain, class_uri):
            if not isinstance(prop_uri, URIRef):
                continue
            is_obj = (prop_uri, RDF.type, OWL.ObjectProperty) in self.graph
            prop_type = "Object Property" if is_obj else "Data Property"
            range_uri = self.graph.value(prop_uri, RDFS.range)
            target = self._get_label(range_uri) if isinstance(range_uri, URIRef) else "Literal"
            label = self._get_label(prop_uri)
            if (label, target) not in seen:
                seen.add((label, target))
                props.append(ConceptProperty(label=label, prop_type=prop_type, target=target))

        for rp in restriction_props:
            if (rp.label, rp.target) not in seen:
                seen.add((rp.label, rp.target))
                props.append(rp)

        return sorted(props, key=lambda x: x.label.lower())

    def _extract_global_properties(self, rdf_type: URIRef, prop_type_label: str) -> List[GlobalProperty]:
        """Extracts all OWL ObjectProperties or DatatypeProperties across the ontology."""
        items: List[GlobalProperty] = []
        seen: Set[str] = set()
        for prop_uri in self.graph.subjects(RDF.type, rdf_type):
            if not isinstance(prop_uri, URIRef):
                continue
            uri_str = str(prop_uri)
            if uri_str in seen:
                continue
            seen.add(uri_str)

            domains = [
                self._get_label(d)
                for d in self.graph.objects(prop_uri, RDFS.domain)
                if isinstance(d, URIRef)
            ]
            ranges = [
                self._get_label(r)
                for r in self.graph.objects(prop_uri, RDFS.range)
                if isinstance(r, URIRef)
            ]

            items.append(
                GlobalProperty(
                    id=self._get_short_name(prop_uri),
                    uri=uri_str,
                    label=self._get_label(prop_uri),
                    prop_type=prop_type_label,
                    domain=", ".join(sorted(domains)) if domains else "Any / Unspecified",
                    range=", ".join(sorted(ranges))
                    if ranges
                    else ("Class" if rdf_type == OWL.ObjectProperty else "Literal"),
                    description=self._get_description(prop_uri),
                )
            )
        return sorted(items, key=lambda x: x.label.lower())

    def build_graph_response(self) -> OntologyGraphResponse:
        classes: Set[URIRef] = {
            s for s in self.graph.subjects(RDF.type, OWL.Class) if isinstance(s, URIRef)
        }

        nodes: Dict[str, ConceptNode] = {}
        parent_map: Dict[str, List[str]] = {str(c): [] for c in classes}
        child_map: Dict[str, List[str]] = {str(c): [] for c in classes}
        class_restriction_clauses: Dict[str, List[str]] = {}

        # Step 1: Build flat ConceptNode objects + Own Descriptions
        for cls_uri in classes:
            uri_str = str(cls_uri)
            tables = self._get_literals(cls_uri, BIZ.mappedTable)
            nl2sql = self._get_literals(cls_uri, BIZ.nl2sqlExample)
            docs = self._get_literals(cls_uri, BIZ.relevantDoc)
            rules = self._get_literals(cls_uri, BIZ.businessRule)

            own_descs, rest_clauses, rest_props = self._extract_class_restrictions(cls_uri)
            class_restriction_clauses[uri_str] = rest_clauses

            nodes[uri_str] = ConceptNode(
                id=self._get_short_name(cls_uri),
                uri=uri_str,
                label=self._get_label(cls_uri),
                description=self._get_description(cls_uri),
                kpis=ConceptKPIs(
                    tables_views=len(tables),
                    nl2sql_examples=len(nl2sql),
                    relevant_docs=len(docs),
                    business_rules=len(rules),
                ),
                tables=tables,
                nl2sql_examples=nl2sql,
                relevant_docs=docs,
                business_rules=rules,
                properties=self._extract_properties(cls_uri, rest_props),
                own_descriptions=own_descs,
            )

        # Step 2: Map rdfs:subClassOf relationships between known classes
        for cls_uri in classes:
            for parent_uri in self.graph.objects(cls_uri, RDFS.subClassOf):
                if isinstance(parent_uri, URIRef) and parent_uri in classes:
                    c_str, p_str = str(cls_uri), str(parent_uri)
                    if p_str not in parent_map[c_str]:
                        parent_map[c_str].append(p_str)
                        child_map[p_str].append(c_str)
                        nodes[c_str].parent_labels.append(nodes[p_str].label)

        # Step 3: Walk ancestors transitively to compute Inherited Descriptions
        def get_all_ancestors(uri_str: str) -> Set[str]:
            ancestors: Set[str] = set()
            stack = list(parent_map.get(uri_str, []))
            while stack:
                curr = stack.pop()
                if curr not in ancestors and curr != uri_str:
                    ancestors.add(curr)
                    stack.extend(parent_map.get(curr, []))
            return ancestors

        for uri_str, node in nodes.items():
            ancestors = get_all_ancestors(uri_str)
            inherited_groups: List[InheritedDescriptionGroup] = []
            for anc_uri in ancestors:
                clauses = class_restriction_clauses.get(anc_uri, [])
                if clauses:
                    anc_node = nodes[anc_uri]
                    inherited_groups.append(
                        InheritedDescriptionGroup(
                            ancestor_id=anc_node.id,
                            ancestor_label=anc_node.label,
                            descriptions=clauses,
                        )
                    )
            inherited_groups.sort(key=lambda g: g.ancestor_label.lower())
            node.inherited_descriptions = inherited_groups

        # Step 4: Recursively assemble tree with cycle protection
        def attach_children(uri_str: str, visited: Set[str]) -> ConceptNode:
            node = nodes[uri_str].model_copy(deep=True)
            visited.add(uri_str)
            for child_uri in sorted(child_map[uri_str]):
                if child_uri not in visited:
                    node.children.append(attach_children(child_uri, visited.copy()))
            return node

        root_uris = sorted([u for u, parents in parent_map.items() if not parents])
        roots = [attach_children(r, set()) for r in root_uris]

        return OntologyGraphResponse(
            ontology_name=self.title,
            total_concepts=len(nodes),
            roots=roots,
            flat_concepts=sorted(nodes.values(), key=lambda x: x.label),
            object_properties=self._extract_global_properties(OWL.ObjectProperty, "Object Property"),
            data_properties=self._extract_global_properties(OWL.DatatypeProperty, "Data Property"),
        )
