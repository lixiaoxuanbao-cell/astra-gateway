#!/bin/bash
git add pyproject.toml docs/PRODUCT_SPEC_V3.0.md docs/TECHNICAL_SPEC_V3.0.md
git add src/ models/ scripts/ docs/ tests/ pyproject.toml
git rm -rf --cached *.pid logs/ data/  2>/dev/null
git commit -m "chore(release): v3.0.0 - Astra Gateway V3.0 Agentic Threading & Isolation"
git tag -a v3.0.0 -m "Release v3.0.0: Strict Bot Isolation, Full MCP Threading, and High-Fidelity Auditing"
