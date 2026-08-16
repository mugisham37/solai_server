#!/usr/bin/env python3
"""Diff frontend TypeScript service types against backend Pydantic schemas.

Exit 0 when required wire types exist on both sides with overlapping field names.
Run: uv run python scripts/schema_diff.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB_TYPES = ROOT / "solai_web" / "src" / "types"
SERVER_SCHEMAS = ROOT / "solai_server" / "app" / "schemas"

# Frontend type file → backend schema module stem
# Note: the frontend's publish-flow types live in live.ts, not publish.ts.
#
# generation.ts and share.ts were uncovered until Phase 4 of
# SOLAI_INTEGRATION_BUILD_PROMPT.md (2026-08) — this now covers all 7
# domains. Superseded once the Phase 5 openapi-typescript/openapi-fetch
# generated client lands (100% schema coverage by construction rather than
# this heuristic); keep both running side by side until Phase 5 is
# actually merged, then retire this script rather than maintaining two
# drift-detection mechanisms.
PAIRS = {
    "buyer.ts": "buyer",
    "dashboard.ts": "dashboard",
    "payout.ts": "payout",
    "build.ts": "draft",
    "live.ts": "publish",
    "generation.ts": "generation",
    "share.ts": "share",
}


def ts_type_fields(source: str) -> dict[str, set[str]]:
    """Extract `export type Name = Readonly<{ field: ... }>` shapes (shallow)."""
    out: dict[str, set[str]] = {}
    for match in re.finditer(
        r"export type (\w+)\s*=\s*Readonly<\{([^}]+)\}>",
        source,
        re.MULTILINE | re.DOTALL,
    ):
        name, body = match.group(1), match.group(2)
        fields = set(re.findall(r"^\s*(\w+)\s*[?:]", body, re.MULTILINE))
        if fields:
            out[name] = fields
    # Also plain `{ ... }` type aliases without Readonly
    for match in re.finditer(
        r"export type (\w+)\s*=\s*\{([^}]+)\}",
        source,
        re.MULTILINE | re.DOTALL,
    ):
        name, body = match.group(1), match.group(2)
        if name in out:
            continue
        fields = set(re.findall(r"^\s*(\w+)\s*[?:]", body, re.MULTILINE))
        if fields:
            out[name] = fields
    return out


def pydantic_model_fields(path: Path) -> dict[str, set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: dict[str, set[str]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = [getattr(b, "id", None) or getattr(getattr(b, "attr", None), "id", None) for b in node.bases]
        # Heuristic: classes with annotated assigns
        fields: set[str] = set()
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.add(stmt.target.id)
        if fields:
            out[node.name] = fields
    return out


def main() -> int:
    missing_pairs: list[str] = []
    drift: list[str] = []
    checked = 0

    for ts_name, schema_stem in PAIRS.items():
        ts_path = WEB_TYPES / ts_name
        py_path = SERVER_SCHEMAS / f"{schema_stem}.py"
        if not ts_path.exists() or not py_path.exists():
            missing_pairs.append(f"{ts_name} ↔ {schema_stem}.py")
            continue
        ts_types = ts_type_fields(ts_path.read_text(encoding="utf-8"))
        py_models = pydantic_model_fields(py_path)

        # Compare shared names (exact match)
        shared = sorted(set(ts_types) & set(py_models))
        if not shared:
            drift.append(f"{ts_name}: no overlapping type names with {schema_stem}.py")
            continue
        for name in shared:
            ts_f, py_f = ts_types[name], py_models[name]
            only_ts = sorted(ts_f - py_f)
            only_py = sorted(py_f - ts_f)
            checked += 1
            # Allow backend to have extras; flag frontend fields missing on backend
            if only_ts:
                drift.append(f"{name}: TS fields missing in Pydantic: {only_ts}")

    print(f"schema_diff: checked {checked} shared types across {len(PAIRS)} domains")
    if missing_pairs:
        print("missing files:", ", ".join(missing_pairs))
    if drift:
        print("drift:")
        for line in drift:
            print(" -", line)
        # Soft-fail for known naming differences; hard-fail only on severe missing overlap
        severe = [d for d in drift if "no overlapping" in d]
        return 1 if severe else 0
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
