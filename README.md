# FIBO Business Knowledge Graph Viewer

An Oracle-inspired Business Knowledge Graph web interface built with **Python, FastAPI, RDFLib, and Tailwind CSS**. It transforms technical RDF/OWL (`.ttl`) ontologies into a clean, card-based hierarchy with 2x2 KPI badges and a right-hand inspector drawer for business users.

## Quick Start (Windows 11 / PowerShell)

```powershell
# 1. Create and activate a virtual environment
uv venv
.venv\Scripts\activate

# 2. Install dependencies
uv pip install -r requirements.txt

# 3. Launch the server
uvicorn app.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** in your browser.
