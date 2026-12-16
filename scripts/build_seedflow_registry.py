"""Codify the SeedFlow specification into a machine-readable registry.

Reads the three verbatim phase compilations in docs/seedflow/ and writes
scia_runtime/seedflow/registry.json: one entry per methodology (SF-01..SF-43) holding
its header, purpose, function, and every organ table (foundations, principles,
ontology, epistemology, thinking patterns, reasoning mechanisms, procedural operations,
reflexive examinations, correlations, overlaps, consolidated anatomy). Every entry
carries the source file, its SHA-256 and the exact line range, so each filter stage
traces back to the words it was derived from. Nothing is paraphrased: cell text is
copied as written, with markdown emphasis removed.

    python scripts/build_seedflow_registry.py          # rebuild
    python scripts/build_seedflow_registry.py --check  # fail if registry.json is stale
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_DIR = ROOT / "docs" / "seedflow"
OUT = ROOT / "scia_runtime" / "seedflow" / "registry.json"

PHASES = [
    {"number": 1, "key": "understand", "name": "Understand", "range": [1, 13],
     "file": "phase-1-understand-sf-01-to-sf-13.md",
     "responsibility": "Establish understanding."},
    {"number": 2, "key": "reason", "name": "Reason", "range": [14, 30],
     "file": "phase-2-reason-sf-14-to-sf-30.md",
     "responsibility": "Transform established understanding into validated reasoning."},
    {"number": 3, "key": "prepare", "name": "Prepare", "range": [31, 43],
     "file": "phase-3-prepare-sf-31-to-sf-43.md",
     "responsibility": "Translate validated reasoning into ethically, practically and accountably prepared action."},
]

# Section number -> registry field. The spec uses the same 13-section anatomy for all 43.
SECTIONS = {
    1: "purpose", 2: "foundations", 3: "principles", 4: "ontology", 5: "epistemology",
    6: "thinking_patterns", 7: "reasoning_mechanisms", 8: "operations", 9: "reflexive_examinations",
    10: "transformation", 11: "correlations", 12: "overlaps", 13: "anatomy",
}

HEADER_RE = re.compile(r"^### (SF-(\d{2})) — (.+?)\s*$")
SECTION_RE = re.compile(r"^## (\d+)\. (.+?)\s*$")
FIELD_RE = re.compile(r"^\*\*(.+?):\*\*\s*(.+?)\s*$")


def clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", text)
    text = text.replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def split_row(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [clean(c) for c in re.split(r"(?<!\\)\|", body)]


def parse_tables(lines: list[str], base: int) -> list[dict]:
    """Every markdown table in a block, with the nearest preceding ### heading as its title."""
    tables, i, title = [], 0, ""
    while i < len(lines):
        line = lines[i]
        if line.startswith("### "):
            title = clean(line[4:])
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            header = split_row(line)
            start = i
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = split_row(lines[i])
                if len(cells) < len(header):
                    cells += [""] * (len(header) - len(cells))
                rows.append(cells[: len(header)])
                i += 1
            # A leading "#" column is only a row number; the order is already kept.
            if header and header[0] in {"#", "No.", ""}:
                header = header[1:]
                rows = [r[1:] for r in rows]
            tables.append({"title": title, "columns": header, "rows": rows, "lines": [base + start, base + i - 1]})
            continue
        i += 1
    return tables


def paragraphs(lines: list[str]) -> list[str]:
    out, buf = [], []
    for line in lines + [""]:
        s = line.strip()
        plain = s and not s.startswith(("|", "<", "#", ">", "-", "{", "*", "---")) or (s.startswith("**") and not s.endswith(":**"))
        if s.startswith("**") and s.endswith("**"):
            plain = False
        if plain and not s.startswith("<"):
            buf.append(s)
        else:
            if buf:
                out.append(clean(" ".join(buf)))
            buf = []
    return [p for p in out if p]


def first_column(tables: list[dict], n: int = 0) -> list[str]:
    return [r[n] for r in tables[0]["rows"] if r and r[n]] if tables else []


def as_records(table: dict | None) -> list[dict]:
    if not table:
        return []
    keys = [re.sub(r"[^a-z0-9]+", "_", c.lower()).strip("_") or f"col{j}" for j, c in enumerate(table["columns"])]
    return [dict(zip(keys, row)) for row in table["rows"]]


def build_methodology(sf_id, number, name, block, start_line, phase, source) -> dict:
    header, sections, current, cur_start = {}, {}, None, 0
    for offset, line in enumerate(block):
        m = SECTION_RE.match(line)
        if m:
            current = int(m.group(1))
            sections[current] = {"heading": clean(m.group(2)), "start": offset, "lines": []}
            continue
        if current is None:
            f = FIELD_RE.match(line)
            if f:
                header[clean(f.group(1)).lower()] = clean(f.group(2))
        elif line.startswith("## ") and not SECTION_RE.match(line):
            current = -1  # e.g. "## Examination status" — outside the anatomy
            sections.setdefault(-1, {"heading": "", "start": offset, "lines": []})
        else:
            sections[current]["lines"].append(line)

    missing = [n for n in SECTIONS if n not in sections]
    if missing:
        raise SystemExit(f"{sf_id}: sections {missing} not found")

    def tables(n):
        s = sections[n]
        return parse_tables(s["lines"], start_line + s["start"] + 1)

    purpose_paras = paragraphs(sections[1]["lines"])
    function = ""
    for line in sections[1]["lines"]:
        fm = re.search(r"fundamental intellectual function is \*\*(.+?)\*\*", line)
        if fm:
            function = clean(fm.group(1))
            break

    anatomy_lines = sections[13]["lines"]
    identity = ""
    for line in anatomy_lines:
        s = line.strip()
        if s.startswith("**") and s.endswith("**") and len(s) > 40:
            identity = clean(s)
            break
    distinctive = next((clean(l) for l in anatomy_lines if "distinctive contribution" in l.lower()), "")

    ops_table = next((t for t in tables(8) if t["rows"]), None)
    reflex_table = next((t for t in tables(9) if t["rows"]), None)
    reason_table = next((t for t in tables(7) if t["rows"]), None)
    ontology_tables = tables(4)

    operations = [
        {"operation": re.sub(r"^\d+\.\s*", "", r[0]), "work": r[1] if len(r) > 1 else "", "result": r[2] if len(r) > 2 else ""}
        for r in (ops_table["rows"] if ops_table else [])
    ]
    reflexive = [
        {"examination": r[0], "deficiency": r[1] if len(r) > 1 else ""}
        for r in (reflex_table["rows"] if reflex_table else [])
    ]
    mechanisms = [
        {"mechanism": r[0], "workings": r[1] if len(r) > 1 else "", "result": r[2] if len(r) > 2 else ""}
        for r in (reason_table["rows"] if reason_table else [])
    ]
    # Correlated methodology ids, from every SF-xx / "NN." mention in section 11.
    correlated = sorted({int(x) for x in re.findall(r"(?:SF-|^\|\s*)(\d{2})\b", "\n".join(sections[11]["lines"]), re.M) if 1 <= int(x) <= 43 and int(x) != number})

    end_line = start_line + len(block) - 1
    return {
        "id": sf_id,
        "number": number,
        "name": name,
        "phase": phase["number"],
        "phase_name": phase["name"],
        "position": header.get("position", f"{number:02d} of 43"),
        "methodological_responsibility": header.get("methodological responsibility", ""),
        "preceding": header.get("preceding methodology", "").rstrip("."),
        "following": header.get("following methodology", "").rstrip("."),
        "function": function,
        "purpose": purpose_paras[0] if purpose_paras else "",
        "purpose_full": purpose_paras,
        "core_identity": identity,
        "distinctive_contribution": distinctive,
        "foundations": first_column(tables(2)),
        "principles": as_records(next((t for t in tables(3) if t["rows"]), None)),
        "ontology_objects": first_column(ontology_tables),
        "ontology_relationships": first_column(ontology_tables[1:]) if len(ontology_tables) > 1 else [],
        "epistemology": [{"title": t["title"], "columns": t["columns"], "rows": t["rows"]} for t in tables(5)],
        "thinking_patterns": first_column(tables(6)),
        "reasoning_mechanisms": mechanisms,
        "operations": operations,
        "reflexive_examinations": reflexive,
        "transformation_tables": [{"title": t["title"], "columns": t["columns"], "rows": t["rows"]} for t in tables(10)],
        "correlated_methodologies": [f"SF-{n:02d}" for n in correlated],
        "overlaps": as_records(next((t for t in tables(12) if t["rows"]), None)),
        "anatomy_counts": {r[0]: r[1] for r in (tables(13)[0]["rows"] if tables(13) else []) if len(r) > 1},
        "source": {
            "file": f"docs/seedflow/{phase['file']}",
            "sha256": source["sha256"],
            "lines": [start_line, end_line],
            "sections": {SECTIONS[n]: [start_line + sections[n]["start"], start_line + sections[n]["start"] + len(sections[n]["lines"])] for n in SECTIONS},
        },
    }


def build() -> dict:
    methodologies, phase_notes = [], []
    for phase in PHASES:
        path = SPEC_DIR / phase["file"]
        raw = path.read_bytes()
        source = {"sha256": hashlib.sha256(raw).hexdigest()}
        lines = raw.decode("utf-8").splitlines()
        heads = [(i, HEADER_RE.match(l)) for i, l in enumerate(lines) if HEADER_RE.match(l)]
        for k, (i, m) in enumerate(heads):
            # A methodology's block ends where the next source message begins (or at end of file).
            limit = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
            stop = next((j for j in range(i + 1, limit) if lines[j].startswith("<!-- source_ordinal")), limit)
            block = lines[i + 1: stop]
            entry = build_methodology(m.group(1), int(m.group(2)), clean(m.group(3)), block, i + 2, phase, source)
            methodologies.append(entry)
        phase_notes.append({k: v for k, v in phase.items() if k != "file"} | {
            "source": {"file": f"docs/seedflow/{phase['file']}", "sha256": source["sha256"]}})

    ids = [m["number"] for m in methodologies]
    if ids != list(range(1, 44)):
        raise SystemExit(f"expected SF-01..SF-43 in order, got {ids}")
    for p in phase_notes:
        lo, hi = p["range"]
        p["methodologies"] = [f"SF-{n:02d}" for n in range(lo, hi + 1)]
    return {
        "name": "SeedFlow",
        "kind": "pre-model cognitive filter",
        "description": "Forty-three methodologies in three cognitive filters (Understand, Reason, Prepare) that an inquiry passes through, in order and without skipping, before it reaches any model.",
        "version": 1,
        "methodology_count": len(methodologies),
        "phases": phase_notes,
        "methodologies": methodologies,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = json.dumps(build(), ensure_ascii=False, indent=1) + "\n"
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("registry.json is stale: run python scripts/build_seedflow_registry.py", file=sys.stderr)
            return 1
        print("registry.json is current")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text) // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
