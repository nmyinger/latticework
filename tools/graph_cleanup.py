import argparse
import copy
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

try:
    from tools.cleanup_rules import RULES
except ImportError:  # pragma: no cover - allow running as script
    from cleanup_rules import RULES

ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
EDGES_PATH = MIND_DIR / "edges" / "edges.jsonl"
CLEANUP_DIR = MIND_DIR / "cleanup"
CLEANUP_LOG = CLEANUP_DIR / "cleanup_log.jsonl"

TEXT_FIELDS = ["summary", "mechanism"]
LIST_FIELDS = [
    "predictions",
    "signals",
    "anti_signals",
    "actions",
    "failure_modes",
    "tags",
    "aliases",
]


@dataclass
class NodeRecord:
    node_id: str
    path: Path
    frontmatter: Dict[str, Any]
    body: str
    created_at: Optional[datetime]
    updated_at: Optional[datetime]


@dataclass
class MergeDecision:
    primary: NodeRecord
    secondary: NodeRecord
    update_bias: bool
    rationale: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def split_frontmatter(text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw = "\n".join(lines[1:idx])
            body = "\n".join(lines[idx + 1 :])
            data = yaml.safe_load(raw) or {}
            return data, body
    return None, text


def build_frontmatter(data: Dict[str, Any]) -> str:
    yaml_block = yaml.safe_dump(data, sort_keys=False, allow_unicode=False)
    return f"---\n{yaml_block}---\n"


def serialize_node(frontmatter: Dict[str, Any], body: str) -> str:
    return build_frontmatter(frontmatter) + body.lstrip("\n")


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def load_nodes() -> Dict[str, NodeRecord]:
    nodes: Dict[str, NodeRecord] = {}
    if not NODES_DIR.exists():
        return nodes
    for path in NODES_DIR.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        frontmatter, body = split_frontmatter(text)
        if not frontmatter:
            continue
        node_id = frontmatter.get("id")
        if not node_id:
            continue
        created_at = parse_datetime(frontmatter.get("created_at"))
        updated_at = parse_datetime(frontmatter.get("updated_at"))
        nodes[node_id] = NodeRecord(
            node_id=node_id,
            path=path,
            frontmatter=frontmatter,
            body=body,
            created_at=created_at,
            updated_at=updated_at,
        )
    return nodes


def node_index_entry(node: NodeRecord) -> Dict[str, object]:
    return {
        "id": node.node_id,
        "type": node.frontmatter.get("type"),
        "title": node.frontmatter.get("title"),
        "summary": node.frontmatter.get("summary"),
        "tags": node.frontmatter.get("tags", []),
    }


def load_edges() -> List[Dict[str, Any]]:
    if not EDGES_PATH.exists():
        return []
    edges: List[Dict[str, Any]] = []
    with EDGES_PATH.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            edges.append(json.loads(line))
    return edges


def write_edges(edges: List[Dict[str, Any]]) -> None:
    EDGES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with EDGES_PATH.open("w", encoding="utf-8") as handle:
        for edge in edges:
            handle.write(json.dumps(edge, ensure_ascii=True) + "\n")


def normalize_item(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def coerce_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def dedupe_preserve(items: List[str]) -> List[str]:
    seen = set()
    result = []
    for item in items:
        key = normalize_item(item)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def dedupe_sources(primary_sources: Any, secondary_sources: Any) -> List[Any]:
    def to_list(value: Any) -> List[Any]:
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [value]

    merged: List[Any] = []
    seen = set()

    for source in to_list(primary_sources) + to_list(secondary_sources):
        if isinstance(source, dict):
            key = json.dumps(source, sort_keys=True)
        else:
            key = normalize_item(str(source))
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(source)
    return merged


def choose_text(primary: str, secondary: str, prefer_secondary: bool) -> str:
    if not primary:
        return secondary
    if not secondary:
        return primary
    primary_score = len(primary)
    secondary_score = len(secondary)
    if prefer_secondary:
        secondary_score += 10
    return secondary if secondary_score > primary_score else primary


def richness_score(node: NodeRecord) -> float:
    score = 0.0
    for field in TEXT_FIELDS:
        value = node.frontmatter.get(field) or ""
        if value:
            score += 1.0 + min(len(value) / 120.0, 2.0)
    for field in LIST_FIELDS:
        items = coerce_list(node.frontmatter.get(field))
        score += 0.4 * len(items)
    if node.body.strip():
        score += min(len(node.body) / 400.0, 1.5)
    return score


def has_new_content(primary: NodeRecord, secondary: NodeRecord) -> bool:
    for field in TEXT_FIELDS:
        primary_text = str(primary.frontmatter.get(field) or "")
        secondary_text = str(secondary.frontmatter.get(field) or "")
        if len(secondary_text) > len(primary_text) + 20:
            return True
    for field in LIST_FIELDS:
        primary_items = {normalize_item(item) for item in coerce_list(primary.frontmatter.get(field))}
        secondary_items = {normalize_item(item) for item in coerce_list(secondary.frontmatter.get(field))}
        if secondary_items - primary_items:
            return True
    return False


def is_secondary_newer(primary: NodeRecord, secondary: NodeRecord) -> bool:
    primary_dt = primary.updated_at or primary.created_at
    secondary_dt = secondary.updated_at or secondary.created_at
    if secondary_dt and not primary_dt:
        return True
    if primary_dt and secondary_dt:
        return secondary_dt > primary_dt
    return False


def extract_notes(body: str) -> List[str]:
    if not body:
        return []
    lines = body.splitlines()
    notes: List[str] = []
    in_notes = False
    for line in lines:
        stripped = line.strip()
        if stripped.lower() == "## notes":
            in_notes = True
            continue
        if in_notes and stripped.startswith("## "):
            break
        if in_notes:
            if stripped.startswith("- "):
                note = stripped[2:].strip()
            elif stripped.startswith("* "):
                note = stripped[2:].strip()
            else:
                continue
            if note:
                notes.append(note)
    return notes


def strip_notes_section(body: str) -> str:
    if not body:
        return ""
    lines = body.splitlines()
    main_lines = []
    in_notes = False
    for line in lines:
        stripped = line.strip()
        if stripped.lower() == "## notes":
            in_notes = True
            continue
        if in_notes and stripped.startswith("## "):
            in_notes = False
        if not in_notes:
            main_lines.append(line)
    main_text = "\n".join(main_lines).rstrip()
    return main_text + ("\n" if main_text else "")


def append_merged_content(base: str, extra: str) -> str:
    if not extra.strip():
        return base.rstrip() + ("\n" if base.strip() else "")
    if not base.strip():
        return extra.rstrip() + "\n"
    if normalize_item(extra) in normalize_item(base):
        return base.rstrip() + "\n"
    merged = base.rstrip() + "\n\n## Merged Notes\n\n" + extra.strip() + "\n"
    return merged


def merge_body(primary_body: str, secondary_body: str) -> str:
    base_body = primary_body if primary_body.strip() else secondary_body
    other_body = secondary_body if base_body is primary_body else primary_body

    if not base_body.strip() and not other_body.strip():
        return ""

    base_main = strip_notes_section(base_body)
    other_main = strip_notes_section(other_body)
    base_notes = extract_notes(base_body)
    other_notes = extract_notes(other_body)

    merged_main = base_main if base_main.strip() else other_main
    if other_main.strip():
        merged_main = append_merged_content(merged_main, other_main)

    merged_notes = dedupe_preserve(base_notes + other_notes)

    if merged_notes:
        notes_block = "\n".join(f"- {note}" for note in merged_notes)
        if merged_main.strip():
            return merged_main.rstrip() + "\n\n## Notes\n\n" + notes_block + "\n"
        return "## Notes\n\n" + notes_block + "\n"
    return merged_main.rstrip() + ("\n" if merged_main.strip() else "")


def merge_frontmatter(
    primary: NodeRecord,
    secondary: NodeRecord,
    update_bias: bool,
) -> Dict[str, Any]:
    merged = dict(primary.frontmatter)

    primary_title = str(primary.frontmatter.get("title") or "")
    secondary_title = str(secondary.frontmatter.get("title") or "")
    if secondary_title and normalize_item(secondary_title) != normalize_item(primary_title):
        aliases = coerce_list(primary.frontmatter.get("aliases"))
        aliases += coerce_list(secondary.frontmatter.get("aliases"))
        aliases.append(secondary_title)
        merged["aliases"] = dedupe_preserve(aliases)

    for field in TEXT_FIELDS:
        merged[field] = choose_text(
            str(primary.frontmatter.get(field) or ""),
            str(secondary.frontmatter.get(field) or ""),
            update_bias,
        )

    for field in LIST_FIELDS:
        if field == "aliases":
            continue
        primary_items = coerce_list(primary.frontmatter.get(field))
        secondary_items = coerce_list(secondary.frontmatter.get(field))
        merged[field] = dedupe_preserve(primary_items + secondary_items)

    merged_visibility = primary.frontmatter.get("visibility") or "private"
    secondary_visibility = secondary.frontmatter.get("visibility") or "private"
    if merged_visibility == "public" or secondary_visibility == "public":
        merged["visibility"] = "public"
    else:
        merged["visibility"] = "private"

    for field in ("power_law_relevance", "confidence"):
        if field in secondary.frontmatter and field not in primary.frontmatter:
            merged[field] = secondary.frontmatter.get(field)

    if "sources" in primary.frontmatter or "sources" in secondary.frontmatter:
        merged["sources"] = dedupe_sources(
            primary.frontmatter.get("sources"),
            secondary.frontmatter.get("sources"),
        )

    merged["updated_at"] = now_iso()
    if not merged.get("created_at"):
        merged["created_at"] = secondary.frontmatter.get("created_at")

    merged["id"] = primary.node_id
    merged["type"] = primary.frontmatter.get("type")
    merged["title"] = primary.frontmatter.get("title")
    return merged


def merge_nodes(decision: MergeDecision) -> Tuple[Dict[str, Any], str]:
    merged_frontmatter = merge_frontmatter(
        decision.primary,
        decision.secondary,
        decision.update_bias,
    )
    merged_body = merge_body(decision.primary.body, decision.secondary.body)
    return merged_frontmatter, merged_body


def choose_edge(edge_a: Dict[str, Any], edge_b: Dict[str, Any]) -> Dict[str, Any]:
    visibility_a = edge_a.get("visibility", "private")
    visibility_b = edge_b.get("visibility", "private")
    if visibility_a != visibility_b:
        if visibility_a == "public":
            return edge_a
        if visibility_b == "public":
            return edge_b

    dt_a = parse_datetime(edge_a.get("created_at"))
    dt_b = parse_datetime(edge_b.get("created_at"))
    if dt_a and dt_b and dt_a != dt_b:
        return edge_a if dt_a < dt_b else edge_b
    if dt_a and not dt_b:
        return edge_a
    if dt_b and not dt_a:
        return edge_b

    def weight(edge: Dict[str, Any]) -> float:
        try:
            return float(edge.get("weight") or 0)
        except (TypeError, ValueError):
            return 0.0

    weight_a = weight(edge_a)
    weight_b = weight(edge_b)
    if weight_b > weight_a:
        return edge_b
    if weight_a > weight_b:
        return edge_a

    rationale_a = str(edge_a.get("rationale") or "")
    rationale_b = str(edge_b.get("rationale") or "")
    if len(rationale_b) > len(rationale_a):
        return edge_b
    return edge_a


def dedupe_edges(edges: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for edge in sorted(edges, key=lambda e: str(e.get("id") or "")):
        key = (
            str(edge.get("from") or ""),
            str(edge.get("to") or ""),
            str(edge.get("rel") or ""),
        )
        if key not in deduped:
            deduped[key] = edge
        else:
            deduped[key] = choose_edge(deduped[key], edge)
    return list(deduped.values())


def rewire_edges(
    edges: List[Dict[str, Any]],
    primary_id: str,
    secondary_id: str,
) -> List[Dict[str, Any]]:
    rewired = []
    for edge in edges:
        from_id = edge.get("from")
        to_id = edge.get("to")
        if from_id == secondary_id:
            from_id = primary_id
        if to_id == secondary_id:
            to_id = primary_id
        if from_id == to_id:
            continue
        edge["from"] = from_id
        edge["to"] = to_id
        rewired.append(edge)
    return dedupe_edges(rewired)


def node_snapshot(node: NodeRecord) -> Dict[str, Any]:
    content = serialize_node(node.frontmatter, node.body)
    return {
        "id": node.node_id,
        "path": str(node.path),
        "content": content,
        "content_hash": content_hash(content),
    }


def snapshot_from_content(node_id: str, path: Path, content: str) -> Dict[str, Any]:
    return {
        "id": node_id,
        "path": str(path),
        "content": content,
        "content_hash": content_hash(content),
    }


def write_node(node: NodeRecord, frontmatter: Dict[str, Any], body: str) -> None:
    content = serialize_node(frontmatter, body)
    node.path.write_text(content, encoding="utf-8")


def generate_merge_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    return f"merge_{stamp}_{suffix}"


def write_log(entry: Dict[str, Any]) -> None:
    CLEANUP_DIR.mkdir(parents=True, exist_ok=True)
    with CLEANUP_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=True) + "\n")


def select_primary(node_a: NodeRecord, node_b: NodeRecord, score: float) -> MergeDecision:
    score_a = richness_score(node_a)
    score_b = richness_score(node_b)

    if score_a > score_b:
        primary = node_a
        secondary = node_b
        rationale = "richer node selected"
    elif score_b > score_a:
        primary = node_b
        secondary = node_a
        rationale = "richer node selected"
    else:
        primary = node_a if node_a.node_id < node_b.node_id else node_b
        secondary = node_b if primary is node_a else node_a
        rationale = "tie on richness; lower id selected"

    update_bias = False
    if is_secondary_newer(primary, secondary) and has_new_content(primary, secondary) and score >= 0.88:
        update_bias = True
        rationale += "; secondary treated as update"

    return MergeDecision(
        primary=primary,
        secondary=secondary,
        update_bias=update_bias,
        rationale=rationale,
    )


def apply_merge(
    decision: MergeDecision,
    edges: List[Dict[str, Any]],
    candidate: Dict[str, Any],
    dry_run: bool,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], Dict[str, Any], str]:
    primary = decision.primary
    secondary = decision.secondary
    affected_ids = {primary.node_id, secondary.node_id}

    edges_before = [
        copy.deepcopy(edge)
        for edge in edges
        if edge.get("from") in affected_ids or edge.get("to") in affected_ids
    ]

    merged_frontmatter, merged_body = merge_nodes(decision)

    edges_after_list = rewire_edges(edges, primary.node_id, secondary.node_id)
    edges_after = [
        copy.deepcopy(edge)
        for edge in edges_after_list
        if edge.get("from") in affected_ids or edge.get("to") in affected_ids
    ]

    merge_id = generate_merge_id()
    primary_after_content = serialize_node(merged_frontmatter, merged_body)
    log_entry = {
        "id": merge_id,
        "ts": now_iso(),
        "rule": candidate.get("rule"),
        "action": "merge" if not dry_run else "merge_preview",
        "confidence": candidate.get("score"),
        "primary_node_id": primary.node_id,
        "merged_node_ids": [secondary.node_id],
        "rationale": decision.rationale,
        "details": candidate.get("details"),
        "operator": "auto",
        "undo_available": not dry_run,
        "dry_run": dry_run,
        "before": {
            "primary": node_snapshot(primary),
            "merged": [node_snapshot(secondary)],
            "edges": edges_before,
        },
        "after": {
            "primary": snapshot_from_content(primary.node_id, primary.path, primary_after_content),
            "merged": [secondary.node_id],
            "edges": edges_after,
        },
    }

    if not dry_run:
        write_node(primary, merged_frontmatter, merged_body)
        if secondary.path.exists():
            secondary.path.unlink()

    write_log(log_entry)
    return edges_after_list, log_entry, merged_frontmatter, merged_body


def run_cleanup(args: argparse.Namespace) -> None:
    nodes = load_nodes()
    edges = load_edges()

    if not nodes:
        print("No nodes found.")
        return

    rule_name = args.rule
    if rule_name not in RULES:
        available = ", ".join(sorted(RULES.keys()))
        raise SystemExit(f"Unknown rule: {rule_name}. Available: {available}")

    candidates = RULES[rule_name](
        [node_index_entry(node) for node in nodes.values()],
        threshold=args.threshold,
        allow_cross_type=args.allow_cross_type,
    )

    candidates.sort(key=lambda item: float(item.get("score") or 0), reverse=True)

    merged_ids = set()
    applied = 0
    for candidate in candidates:
        if args.max_merges and applied >= args.max_merges:
            break

        node_a_id = candidate.get("a_id")
        node_b_id = candidate.get("b_id")
        if not node_a_id or not node_b_id:
            continue
        if node_a_id in merged_ids or node_b_id in merged_ids:
            continue
        if node_a_id not in nodes or node_b_id not in nodes:
            continue

        decision = select_primary(nodes[node_a_id], nodes[node_b_id], float(candidate.get("score") or 0))
        edges, log_entry, merged_frontmatter, merged_body = apply_merge(
            decision,
            edges,
            candidate,
            args.dry_run,
        )
        applied += 1

        merged_ids.add(decision.secondary.node_id)
        nodes.pop(decision.secondary.node_id, None)

        if merged_frontmatter and merged_body is not None:
            nodes[decision.primary.node_id] = NodeRecord(
                node_id=decision.primary.node_id,
                path=decision.primary.path,
                frontmatter=merged_frontmatter,
                body=merged_body,
                created_at=parse_datetime(merged_frontmatter.get("created_at")),
                updated_at=parse_datetime(merged_frontmatter.get("updated_at")),
            )

        if log_entry:
            undo_hint = ""
            if log_entry.get("undo_available"):
                undo_hint = f"Undo: python tools/graph_cleanup.py --undo {log_entry['id']}"
            print(
                f"Merged {decision.secondary.node_id} -> {decision.primary.node_id} "
                f"(score {candidate.get('score'):.2f}). {undo_hint}".strip()
            )

    if not args.dry_run and applied:
        write_edges(edges)

    if applied == 0:
        print("No merges applied.")


def load_log_entry(merge_id: str) -> Optional[Dict[str, Any]]:
    if not CLEANUP_LOG.exists():
        return None
    with CLEANUP_LOG.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("id") == merge_id:
                return entry
    return None


def undo_merge(merge_id: str, force: bool = False) -> None:
    entry = load_log_entry(merge_id)
    if not entry:
        print(f"No log entry found for {merge_id}.")
        return

    if entry.get("action") not in ("merge", "merge_preview"):
        print(f"Log entry {merge_id} is not a merge action.")
        return

    if entry.get("action") == "merge_preview":
        print(f"Merge {merge_id} was a dry run; no undo needed.")
        return

    before = entry.get("before", {})
    primary = before.get("primary")
    merged_nodes = before.get("merged", [])
    edges_before = before.get("edges", [])

    drifted = []
    for node in [primary] + list(merged_nodes):
        if not node:
            continue
        path = node.get("path")
        expected_hash = node.get("content_hash")
        if not expected_hash or not path:
            continue
        node_path = Path(path)
        if not node_path.exists():
            drifted.append(node.get("id"))
            continue
        current_content = node_path.read_text(encoding="utf-8")
        if content_hash(current_content) != expected_hash:
            drifted.append(node.get("id"))

    if drifted and not force:
        print(
            "Undo aborted; node content has changed since merge: "
            + ", ".join(sorted(set(drifted)))
        )
        print("Re-run with --force to override.")
        return

    affected_ids = set()
    if primary:
        affected_ids.add(primary.get("id"))
    for node in merged_nodes:
        if node.get("id"):
            affected_ids.add(node.get("id"))

    if primary and primary.get("path"):
        Path(primary["path"]).write_text(primary.get("content", ""), encoding="utf-8")

    for node in merged_nodes:
        path = node.get("path")
        if not path:
            continue
        Path(path).write_text(node.get("content", ""), encoding="utf-8")

    edges = load_edges()
    edges = [
        edge
        for edge in edges
        if edge.get("from") not in affected_ids and edge.get("to") not in affected_ids
    ]
    edges.extend(edges_before)
    write_edges(dedupe_edges(edges))

    undo_entry = {
        "id": f"undo_{merge_id}",
        "ts": now_iso(),
        "action": "undo",
        "undo_of": merge_id,
        "operator": "auto",
    }
    write_log(undo_entry)

    print(f"Undo complete for {merge_id}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-merge overlapping nodes and log actions.")
    parser.add_argument("--rule", default="overlap_merge")
    parser.add_argument("--threshold", type=float, default=0.84)
    parser.add_argument("--allow-cross-type", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-merges", type=int, default=None)
    parser.add_argument("--undo")
    parser.add_argument("--force", action="store_true", help="Force undo despite content drift.")
    args = parser.parse_args()

    if args.undo:
        undo_merge(args.undo, force=args.force)
        return

    run_cleanup(args)


if __name__ == "__main__":
    main()
