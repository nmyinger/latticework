"""Latticework Autopilot — one command to process, approve, enrich, connect, and rebuild.

Usage:
    python tools/autopilot.py                    # full run with LLM
    python tools/autopilot.py --no-llm           # heuristic only, no API calls
    python tools/autopilot.py --dry-run           # preview without writing
    python tools/autopilot.py --confidence 0.4    # lower auto-approve threshold
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import yaml
except ImportError as exc:
    raise SystemExit("pyyaml is required. Install with: pip install pyyaml") from exc

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# -- Path setup ---------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
EDGES_PATH = MIND_DIR / "edges" / "edges.jsonl"
INBOX_DIR = MIND_DIR / "inbox"
THOUGHTS_PATH = INBOX_DIR / "thoughts.jsonl"
SUGGESTIONS_PATH = INBOX_DIR / "suggestions.jsonl"

# -- Reuse existing tools via import ------------------------------------------

sys.path.insert(0, str(ROOT))

from tools.suggest import suggest_from_text, resolve_llm_config, LlmConfig
from tools.apply_suggestions import (
    approve_suggestion,
    apply_approved_suggestions,
    load_jsonl,
    write_jsonl_lines,
    split_frontmatter,
    build_frontmatter,
    next_edge_id,
)
from tools.graph_cleanup import run_cleanup as _run_cleanup
from tools.build_graph import build_graph

# -- Constants ----------------------------------------------------------------

DEFAULT_CONFIDENCE_THRESHOLD = 0.5

REQUIRED_FIELDS = ["summary", "mechanism", "predictions", "actions"]

ALLOWED_EDGE_TYPES = [
    "supports",
    "contradicts",
    "depends_on",
    "amplifies",
    "special_case_of",
    "often_confused_with",
]


# -- Helpers ------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(msg: str) -> None:
    print(f"[autopilot] {msg}")


def load_nodes_full() -> List[Tuple[Path, Dict[str, Any], str]]:
    """Return list of (path, frontmatter, body) for all canonical nodes."""
    results = []
    if not NODES_DIR.exists():
        return results
    for path in sorted(NODES_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        fm, body = split_frontmatter(text)
        if fm and fm.get("id"):
            results.append((path, fm, body))
    return results


def load_edge_set() -> Set[Tuple[str, str]]:
    """Return set of (from, to) pairs for existing edges (direction-aware)."""
    edges = load_jsonl(EDGES_PATH)
    return {(e.get("from", ""), e.get("to", "")) for e in edges}


# -- Step 1: Process unprocessed thoughts -------------------------------------


def find_unprocessed_thoughts() -> List[Dict[str, Any]]:
    """Find thoughts that have no corresponding suggestion.

    Matches by thought ID *and* by text content (since suggest_from_text
    creates its own thought entry with a new ID).
    """
    thoughts = load_jsonl(THOUGHTS_PATH)
    suggestions = load_jsonl(SUGGESTIONS_PATH)
    processed_ids = {s.get("thought_id") for s in suggestions}

    # Also collect text of all thoughts that DO have suggestions,
    # so we can skip duplicates by content.
    processed_texts: Set[str] = set()
    thought_by_id = {t.get("id"): t for t in thoughts}
    for s in suggestions:
        tid = s.get("thought_id")
        if tid and tid in thought_by_id:
            processed_texts.add(thought_by_id[tid].get("text", "").strip().lower())

    unprocessed = []
    for t in thoughts:
        if t.get("id") in processed_ids:
            continue
        if t.get("text", "").strip().lower() in processed_texts:
            continue
        unprocessed.append(t)
    return unprocessed


def process_thoughts(use_llm: bool, dry_run: bool) -> int:
    """Run suggest on each unprocessed thought. Returns count processed."""
    unprocessed = find_unprocessed_thoughts()
    if not unprocessed:
        log("No unprocessed thoughts.")
        return 0

    log(f"Found {len(unprocessed)} unprocessed thought(s).")
    if dry_run:
        for t in unprocessed:
            log(f"  [dry-run] Would process: {t.get('text', '')[:80]}")
        return len(unprocessed)

    for t in unprocessed:
        text = t.get("text", "")
        if not text.strip():
            continue
        log(f"  Processing: {text[:80]}...")
        suggest_from_text(text=text, use_llm=use_llm)

    return len(unprocessed)


# -- Step 2: Auto-approve high-confidence suggestions -------------------------


def auto_approve(confidence_threshold: float, dry_run: bool) -> int:
    """Approve pending suggestions where min confidence >= threshold."""
    suggestions = load_jsonl(SUGGESTIONS_PATH)
    approved_count = 0

    for suggestion in suggestions:
        if suggestion.get("status") != "pending":
            continue

        proposals = suggestion.get("proposals", [])
        if not proposals:
            continue

        confidences = [p.get("confidence", 0) for p in proposals]
        min_conf = min(confidences) if confidences else 0

        if min_conf >= confidence_threshold:
            sid = suggestion.get("id", "?")
            if dry_run:
                log(f"  [dry-run] Would approve {sid} (min confidence {min_conf:.2f})")
            else:
                approve_suggestion(sid)
                log(f"  Approved {sid} (min confidence {min_conf:.2f})")
            approved_count += 1

    return approved_count


# -- Step 3: Apply approved suggestions --------------------------------------


def apply_suggestions(dry_run: bool) -> List[str]:
    if dry_run:
        suggestions = load_jsonl(SUGGESTIONS_PATH)
        pending = [s for s in suggestions if s.get("status") == "approved"]
        if pending:
            log(f"  [dry-run] Would apply {len(pending)} approved suggestion(s).")
        return [s.get("id", "") for s in pending]

    applied = apply_approved_suggestions()
    if applied:
        log(f"  Applied {len(applied)} suggestion(s): {', '.join(applied)}")
    else:
        log("  No approved suggestions to apply.")
    return applied


# -- Step 4: Graph cleanup (merge duplicates) ---------------------------------


def cleanup(dry_run: bool) -> None:
    args = SimpleNamespace(
        rule="overlap_merge",
        threshold=0.84,
        allow_cross_type=False,
        dry_run=dry_run,
        max_merges=None,
    )
    _run_cleanup(args)


# -- Step 5: Enrich weak nodes via LLM ---------------------------------------


def find_weak_nodes() -> List[Tuple[Path, Dict[str, Any], str]]:
    """Find nodes missing required fields."""
    weak = []
    for path, fm, body in load_nodes_full():
        missing = []
        for field in REQUIRED_FIELDS:
            value = fm.get(field)
            if not value or (isinstance(value, list) and len(value) == 0):
                missing.append(field)
        if missing:
            weak.append((path, fm, body))
    return weak


def enrich_node_llm(
    fm: Dict[str, Any],
    body: str,
    config: LlmConfig,
) -> Optional[Dict[str, Any]]:
    """Use LLM to fill in missing fields for a node."""
    if OpenAI is None or not config.api_key:
        return None

    missing = []
    for field in REQUIRED_FIELDS:
        value = fm.get(field)
        if not value or (isinstance(value, list) and len(value) == 0):
            missing.append(field)

    if not missing:
        return None

    client_args: Dict[str, Any] = {"api_key": config.api_key}
    if config.base_url:
        client_args["base_url"] = config.base_url
    client = OpenAI(**client_args)

    system = (
        "You are a knowledge architect. Given a mental model node with some fields "
        "already filled in, fill in the missing fields. Return JSON only with the "
        "missing field names as keys. For list fields, return arrays of strings. "
        "For text fields, return a string. Be concise and specific."
    )

    user_msg = {
        "node_title": fm.get("title", ""),
        "node_type": fm.get("type", "mental_model"),
        "existing_fields": {k: v for k, v in fm.items() if v},
        "notes": body.strip() if body.strip() else None,
        "missing_fields": missing,
        "field_descriptions": {
            "summary": "One sentence claim or thesis",
            "mechanism": "Why/how it works (1-2 sentences)",
            "predictions": "List of testable predictions or observable consequences",
            "actions": "List of actions you take because of this model",
            "signals": "List of signals that confirm the model",
            "anti_signals": "List of signals that would disconfirm the model",
            "failure_modes": "List of ways this model can be misapplied",
        },
    }

    response = client.chat.completions.create(
        model=config.model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user_msg)},
        ],
        temperature=config.temperature,
        response_format={"type": "json_object"},
    )

    content = response.choices[0].message.content
    if not content:
        return None
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return None


def enrich_nodes(use_llm: bool, dry_run: bool) -> int:
    """Enrich nodes that are missing required fields."""
    weak = find_weak_nodes()
    if not weak:
        log("All nodes have required fields.")
        return 0

    log(f"Found {len(weak)} node(s) needing enrichment.")

    if not use_llm:
        for path, fm, _ in weak:
            missing = [f for f in REQUIRED_FIELDS if not fm.get(f) or (isinstance(fm.get(f), list) and len(fm.get(f)) == 0)]
            log(f"  {fm.get('id')}: missing {', '.join(missing)} (skipped, no LLM)")
        return 0

    config = resolve_llm_config()
    enriched_count = 0

    for path, fm, body in weak:
        node_id = fm.get("id", "?")
        missing = [f for f in REQUIRED_FIELDS if not fm.get(f) or (isinstance(fm.get(f), list) and len(fm.get(f)) == 0)]
        log(f"  Enriching {node_id} (missing: {', '.join(missing)})...")

        if dry_run:
            log(f"    [dry-run] Would call LLM to fill: {', '.join(missing)}")
            enriched_count += 1
            continue

        result = enrich_node_llm(fm, body, config)
        if not result:
            log(f"    LLM returned no result for {node_id}.")
            continue

        updated_fm = dict(fm)
        for field in missing:
            if field in result and result[field]:
                updated_fm[field] = result[field]

        updated_fm["updated_at"] = now_iso()

        new_content = build_frontmatter(updated_fm)
        if body.strip():
            new_content += body.lstrip("\n")
        else:
            new_content += "\n## Notes\n\n"
        path.write_text(new_content, encoding="utf-8")
        log(f"    Enriched {node_id}.")
        enriched_count += 1

    return enriched_count


# -- Step 6: Discover missing edges via LLM ----------------------------------


def discover_edges_llm(
    nodes: List[Dict[str, Any]],
    existing_edges: Set[Tuple[str, str]],
    config: LlmConfig,
) -> List[Dict[str, Any]]:
    """Ask LLM to find relationships between nodes that aren't yet connected."""
    if OpenAI is None or not config.api_key:
        return []
    if len(nodes) < 2:
        return []

    client_args: Dict[str, Any] = {"api_key": config.api_key}
    if config.base_url:
        client_args["base_url"] = config.base_url
    client = OpenAI(**client_args)

    node_summaries = [
        {
            "id": n.get("id"),
            "title": n.get("title"),
            "type": n.get("type"),
            "summary": n.get("summary", ""),
            "tags": n.get("tags", []),
        }
        for n in nodes
    ]

    existing_list = [
        {"from": f, "to": t} for f, t in existing_edges if f and t
    ]

    system = (
        "You are a knowledge architect. Given a set of mental model nodes and "
        "their existing edges, propose NEW edges that are missing. "
        "Only propose edges with clear, defensible rationale. "
        "Return JSON only."
    )

    user_msg = {
        "nodes": node_summaries,
        "existing_edges": existing_list,
        "allowed_edge_types": ALLOWED_EDGE_TYPES,
        "schema": {
            "new_edges": [
                {
                    "from": "node_id",
                    "to": "node_id",
                    "rel": "supports",
                    "weight": 0.7,
                    "rationale": "Why this relationship exists",
                }
            ]
        },
        "instructions": [
            "Only propose edges between nodes in the list.",
            "Do not duplicate existing edges.",
            "Use allowed_edge_types only.",
            "Be conservative — only propose edges with clear reasoning.",
        ],
    }

    response = client.chat.completions.create(
        model=config.model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user_msg)},
        ],
        temperature=config.temperature,
        response_format={"type": "json_object"},
    )

    content = response.choices[0].message.content
    if not content:
        return []
    try:
        result = json.loads(content)
    except json.JSONDecodeError:
        return []

    return result.get("new_edges", [])


def discover_edges(use_llm: bool, dry_run: bool) -> int:
    """Find and create missing edges between existing nodes."""
    nodes_data = load_nodes_full()
    if len(nodes_data) < 2:
        log("Need at least 2 nodes for edge discovery.")
        return 0

    existing_edges = load_edge_set()
    node_fms = [fm for _, fm, _ in nodes_data]
    node_ids = {fm.get("id") for fm in node_fms}

    if not use_llm:
        log("Edge discovery requires LLM. Skipping (--no-llm).")
        return 0

    config = resolve_llm_config()
    log("Discovering missing edges...")

    proposed = discover_edges_llm(node_fms, existing_edges, config)
    if not proposed:
        log("  No new edges proposed.")
        return 0

    # Filter to valid, non-duplicate edges
    valid = []
    for edge in proposed:
        from_id = edge.get("from", "")
        to_id = edge.get("to", "")
        rel = edge.get("rel", "")
        if from_id not in node_ids or to_id not in node_ids:
            continue
        if from_id == to_id:
            continue
        if rel not in ALLOWED_EDGE_TYPES:
            continue
        if (from_id, to_id) in existing_edges:
            continue
        valid.append(edge)

    if not valid:
        log("  All proposed edges already exist or are invalid.")
        return 0

    log(f"  Found {len(valid)} new edge(s) to create.")

    if dry_run:
        for e in valid:
            log(f"    [dry-run] {e['from']} --{e['rel']}--> {e['to']}: {e.get('rationale', '')[:60]}")
        return len(valid)

    edges_list = load_jsonl(EDGES_PATH)
    edge_counter = 0
    for edge in valid:
        edge_id, edge_counter = next_edge_id(edges_list, edge_counter)
        new_edge = {
            "id": edge_id,
            "from": edge["from"],
            "to": edge["to"],
            "rel": edge["rel"],
            "weight": edge.get("weight", 0.6),
            "rationale": edge.get("rationale", ""),
            "visibility": "private",
            "created_at": now_iso(),
            "created_from": "autopilot",
        }
        edges_list.append(new_edge)
        log(f"    Created {edge_id}: {edge['from']} --{edge['rel']}--> {edge['to']}")

    write_jsonl_lines(EDGES_PATH, edges_list)
    return len(valid)


# -- Orchestrator -------------------------------------------------------------


def run_autopilot(
    use_llm: bool = True,
    dry_run: bool = False,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> Dict[str, Any]:
    """Run the full autopilot pipeline. Returns a summary dict."""
    summary: Dict[str, Any] = {}

    log("=" * 60)
    log("STEP 1: Process unprocessed thoughts")
    log("-" * 40)
    summary["thoughts_processed"] = process_thoughts(use_llm=use_llm, dry_run=dry_run)

    log("")
    log("STEP 2: Auto-approve high-confidence suggestions")
    log("-" * 40)
    summary["suggestions_approved"] = auto_approve(
        confidence_threshold=confidence_threshold, dry_run=dry_run,
    )

    log("")
    log("STEP 3: Apply approved suggestions")
    log("-" * 40)
    applied = apply_suggestions(dry_run=dry_run)
    summary["suggestions_applied"] = len(applied)

    log("")
    log("STEP 4: Graph cleanup (merge duplicates)")
    log("-" * 40)
    cleanup(dry_run=dry_run)

    log("")
    log("STEP 5: Enrich weak nodes")
    log("-" * 40)
    summary["nodes_enriched"] = enrich_nodes(use_llm=use_llm, dry_run=dry_run)

    log("")
    log("STEP 6: Discover missing edges")
    log("-" * 40)
    summary["edges_discovered"] = discover_edges(use_llm=use_llm, dry_run=dry_run)

    log("")
    log("STEP 7: Rebuild graph artifacts")
    log("-" * 40)
    if dry_run:
        log("  [dry-run] Would rebuild graph.")
    else:
        graph = build_graph()
        summary["final_nodes"] = len(graph.get("nodes", []))
        summary["final_edges"] = len(graph.get("edges", []))
        summary["final_trees"] = len(graph.get("trees", []))
        log(
            f"  Built graph: {summary['final_nodes']} nodes, "
            f"{summary['final_edges']} edges, {summary['final_trees']} trees."
        )

    log("")
    log("=" * 60)
    log("AUTOPILOT COMPLETE")
    for key, value in summary.items():
        log(f"  {key}: {value}")
    log("=" * 60)

    return summary


# -- CLI ----------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Latticework Autopilot: process, approve, enrich, connect, rebuild."
    )
    parser.add_argument(
        "--no-llm", action="store_true",
        help="Skip all LLM calls; use heuristic fallback only.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Preview all changes without writing anything.",
    )
    parser.add_argument(
        "--confidence", type=float, default=DEFAULT_CONFIDENCE_THRESHOLD,
        help=f"Min confidence to auto-approve suggestions (default {DEFAULT_CONFIDENCE_THRESHOLD}).",
    )
    args = parser.parse_args()

    if load_dotenv:
        load_dotenv()

    run_autopilot(
        use_llm=not args.no_llm,
        dry_run=args.dry_run,
        confidence_threshold=args.confidence,
    )


if __name__ == "__main__":
    main()
