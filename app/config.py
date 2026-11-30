"""
Configuration module.
Centralizes file paths and RDF namespaces so the parser remains decoupled from hardcoded URIs.
"""
from pathlib import Path
from rdflib import Namespace

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ONTOLOGY_PATH = BASE_DIR / "data" / "sample_fibo.ttl"
TEMPLATES_DIR = BASE_DIR / "templates"

# Custom business metadata namespace used to populate Oracle-style KPI badges
BIZ = Namespace("http://enterprise.bank.org/ontology/business-meta#")
