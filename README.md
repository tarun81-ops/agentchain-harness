# Harness — Agentic Arena Round 2 (AI-02)

A reusable execution harness that helps an LLM agent finish unfamiliar tool-using tasks
despite interruptions (timeouts after success, ambiguous `pending` status, mid-run goal
changes, noisy outputs), compared against the same model with the same tools, tasks and limits.

## Setup (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # then put your key in .env
pytest
```
