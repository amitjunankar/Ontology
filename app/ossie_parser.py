"""
Apache Ossie (Incubating) YAML Parser.
Converts one or more Apache Ossie semantic model files (.yaml / .yml) into a unified
OntologyGraphResponse contract used by the Oracle-style Business Knowledge Graph UI.
"""
from typing import Any, Dict, List, Optional, Set, Tuple
import yaml

from app.models import ConceptKPIs, ConceptNode, ConceptProperty, OntologyGraphResponse


class OssieParser:
    def __init__(
        self,
        yaml_bytes: Optional[bytes] = None,
        yaml_files: Optional[List[Tuple[str, bytes]]] = None,
    ):
        self.documents: List[Tuple[str, Dict[str, Any]]] = []
        if yaml_files:
            for fname, raw in yaml_files:
                parsed = yaml.safe_load(raw.decode("utf-8")) or {}
                if not isinstance(parsed, dict):
                    raise ValueError(
                        f"Invalid Apache Ossie YAML in '{fname}': top-level document must be a mapping."
                    )
                self.documents.append((fname, parsed))
        elif yaml_bytes is not None:
            parsed = yaml.safe_load(yaml_bytes.decode("utf-8")) or {}
            if not isinstance(parsed, dict):
                raise ValueError("Invalid Apache Ossie YAML: top-level document must be a mapping.")
            self.documents.append(("model.yaml", parsed))
        else:
            raise ValueError("Provide either yaml_bytes or yaml_files.")

    def _extract_ai_context(self, item: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
        """Extracts nl2sql_examples, docs, and instructions/rules from Ossie ai_context."""
        ctx = item.get("ai_context") or {}
        nl2sql: List[str] = []
        docs: List[str] = []
        rules: List[str] = []

        if isinstance(ctx, dict):
            instr = ctx.get("instructions")
            if isinstance(instr, str) and instr.strip():
                rules.append(instr.strip())
            elif isinstance(instr, list):
                rules.extend([str(r) for r in instr])

            for key in ("nl2sql_examples", "examples", "verified_queries"):
                val = ctx.get(key)
                if isinstance(val, list):
                    nl2sql.extend([str(v) for v in val])

            val_docs = ctx.get("docs")
            if isinstance(val_docs, list):
                docs.extend([str(d) for d in val_docs])

        return nl2sql, docs, rules

    @staticmethod
    def _merge_unique(existing: List[str], incoming: List[str]) -> List[str]:
        seen = set(existing)
        for item in incoming:
            if item not in seen:
                existing.append(item)
                seen.add(item)
        return existing

    def build_graph_response(self) -> OntologyGraphResponse:
        if len(self.documents) == 1:
            _, first_doc = self.documents[0]
            model_name = first_doc.get("name", "Apache Ossie Semantic Model")
            version = first_doc.get("version", "")
            title = f"Apache Ossie: {model_name}" + (f" (v{version})" if version else "")
        else:
            names = [doc.get("name") or fname for fname, doc in self.documents]
            title = f"Apache Ossie ({len(self.documents)} files): " + ", ".join(names[:3])
            if len(names) > 3:
                title += f" +{len(names) - 3} more"

        nodes: Dict[str, ConceptNode] = {}
        parent_map: Dict[str, List[str]] = {}
        child_map: Dict[str, List[str]] = {}
        all_relationships: List[Dict[str, Any]] = []

        for fname, data in self.documents:
            model_name = data.get("name", fname)
            datasets = data.get("datasets") or []
            relationships = data.get("relationships") or []
            all_relationships.extend([r for r in relationships if isinstance(r, dict)])

            for ds in datasets:
                if not isinstance(ds, dict) or not ds.get("name"):
                    continue

                name = str(ds["name"])
                source = ds.get("source")
                tables = [str(source)] if source else []
                nl2sql, docs, rules = self._extract_ai_context(ds)

                props: List[ConceptProperty] = []
                for fld in ds.get("fields") or []:
                    if isinstance(fld, dict) and fld.get("name"):
                        expr = (fld.get("expression") or {}).get("sql", "")
                        is_time = bool((fld.get("dimension") or {}).get("is_time"))
                        prop_type = "Time Dimension" if is_time else "Dimension / Field"
                        props.append(
                            ConceptProperty(
                                label=str(fld["name"]),
                                prop_type=prop_type,
                                target=str(expr) if expr else "column",
                            )
                        )

                for met in ds.get("metrics") or []:
                    if isinstance(met, dict) and met.get("name"):
                        expr = (met.get("expression") or {}).get("sql", "")
                        props.append(
                            ConceptProperty(
                                label=str(met["name"]),
                                prop_type="Metric",
                                target=str(expr) if expr else "aggregate",
                            )
                        )
                        if expr and not nl2sql:
                            nl2sql.append(f"{met['name']}: {expr}")

                if name in nodes:
                    existing = nodes[name]
                    self._merge_unique(existing.tables, tables)
                    self._merge_unique(existing.nl2sql_examples, nl2sql)
                    self._merge_unique(existing.relevant_docs, docs)
                    self._merge_unique(existing.business_rules, rules)
                    existing_prop_keys = {(p.label, p.prop_type, p.target) for p in existing.properties}
                    for p in props:
                        if (p.label, p.prop_type, p.target) not in existing_prop_keys:
                            existing.properties.append(p)
                    existing.kpis = ConceptKPIs(
                        tables_views=len(existing.tables),
                        nl2sql_examples=len(existing.nl2sql_examples),
                        relevant_docs=len(existing.relevant_docs),
                        business_rules=len(existing.business_rules),
                    )
                else:
                    nodes[name] = ConceptNode(
                        id=name,
                        uri=f"ossie://{model_name}/{name}",
                        label=name,
                        description=str(ds.get("description") or "Apache Ossie dataset."),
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
                        properties=props,
                    )
                    parent_map[name] = []
                    child_map[name] = []

        for rel in all_relationships:
            child_name = rel.get("from")
            parent_name = rel.get("to")
            if child_name in nodes and parent_name in nodes:
                if parent_name not in parent_map[child_name]:
                    parent_map[child_name].append(parent_name)
                    child_map[parent_name].append(child_name)
                    nodes[child_name].parent_labels.append(parent_name)

        def attach_children(node_id: str, visited: Set[str]) -> ConceptNode:
            node = nodes[node_id].model_copy(deep=True)
            visited.add(node_id)
            for child_id in sorted(child_map.get(node_id, [])):
                if child_id not in visited:
                    node.children.append(attach_children(child_id, visited.copy()))
            return node

        root_ids = sorted([n for n, parents in parent_map.items() if not parents])
        roots = [attach_children(r, set()) for r in root_ids]

        return OntologyGraphResponse(
            ontology_name=title,
            total_concepts=len(nodes),
            roots=roots,
            flat_concepts=sorted(nodes.values(), key=lambda x: x.label),
        )
