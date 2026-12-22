#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && ../.venv/bin/python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000) &
sleep 4
.venv/bin/python -m streamlit run frontend/app.py --server.port 8501
