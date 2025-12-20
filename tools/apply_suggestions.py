import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
EDGES_PATH = MIND_DIR / "edges" / "edges.jsonl"
INBOX_DIR = MIND_DIR / "inbox"
SUGGESTIONS_PATH = INBOX_DIR / "suggestions.jsonl"

ALLOWED_EDGE_TYPES = {
    "supports",
    "contradicts",
    "depends_on",
    "amplifies",
    "special_case_of",
    "often_confused_with",
}

TYPE_PREFIX = {
    "mental_model": "mm",
    "case_study": "cs",
    "concept": "concept",
    "heuristic": "heuristic",
    "principle": "principle",
    "bias": "bias",
    "person": "person",
    "book": "book",
    "question": "question",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    items = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            items.append(json.loads(line))
    return items


def write_jsonl_lines(path: Path, items: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for item in items:
            handle.write(json.dumps(item, ensure_ascii=True) + "\n")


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


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9\s_-]", "", value)
    value = re.sub(r"[\s_-]+", "_", value).strip("_")
    return value or "node"


def next_node_id(node_type: str) -> str:
    prefix = TYPE_PREFIX.get(node_type, "node")
    max_num = 0
    for path in NODES_DIR.glob("*.md"):
        frontmatter, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        if not frontmatter:
            continue
        node_id = frontmatter.get("id", "")
        match = re.match(rf"^{re.escape(prefix)}_(\d+)$", node_id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"{prefix}_{max_num + 1:06d}"


def next_edge_id(existing: List[Dict[str, Any]], counter: int) -> str:
    max_num = counter
    for edge in existing:
        edge_id = edge.get("id", "")
        match = re.match(r"^e_(\d+)$", edge_id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"e_{max_num + 1:08d}", max_num + 1


def find_node_path(node_id: str) -> Optional[Path]:
    for path in NODES_DIR.glob("*.md"):
        frontmatter, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        if frontmatter and frontmatter.get("id") == node_id:
            return path
    return None


def promote_draft(draft_path: Path) -> Tuple[str, Path]:
    text = draft_path.read_text(encoding="utf-8")
    frontmatter, body = split_frontmatter(text)
    if not frontmatter:
        raise ValueError(f"Draft missing frontmatter: {draft_path}")

    node_type = frontmatter.get("type", "mental_model")
    new_id = next_node_id(node_type)
    title = frontmatter.get("title", new_id)

    frontmatter["id"] = new_id
    frontmatter.pop("status", None)
    frontmatter["updated_at"] = now_iso()

    filename = f"{new_id}_{slugify(title)}.md"
    target_path = NODES_DIR / filename
    target_path.write_text(build_frontmatter(frontmatter) + body, encoding="utf-8")

    draft_path.unlink(missing_ok=True)
    return new_id, target_path


def append_example(node_id: str, note: str) -> bool:
    path = find_node_path(node_id)
    if not path:
        return False
    text = path.read_text(encoding="utf-8")
    if "## Notes" in text:
        updated = text.rstrip() + f"\n- {note}\n"
    else:
        updated = text.rstrip() + "\n\n## Notes\n\n- " + note + "\n"
    path.write_text(updated, encoding="utf-8")
    return True


def apply_approved_suggestions() -> List[str]:
    NODES_DIR.mkdir(parents=True, exist_ok=True)
    EDGES_PATH.parent.mkdir(parents=True, exist_ok=True)

    suggestions = load_jsonl(SUGGESTIONS_PATH)
    existing_edges = load_jsonl(EDGES_PATH)
    edge_counter = 0

    applied_ids: List[str] = []
    draft_id_map: Dict[str, str] = {}

    for suggestion in suggestions:
        if suggestion.get("status") != "approved":
            continue

        applied_any = False
        for proposal in suggestion.get("proposals", []):
            kind = proposal.get("kind")
            if kind == "new_node_draft":
                draft_path = Path(proposal.get("draft_path", ""))
                if not draft_path.exists():
                    continue
                new_id, _ = promote_draft(draft_path)
                draft_id_map[proposal.get("draft_id", "")] = new_id
                applied_any = True
            elif kind == "attach_example":
                target = proposal.get("target_node")
                note = proposal.get("note")
                if target and note:
                    target = draft_id_map.get(target, target)
                    if append_example(target, note):
                        applied_any = True

        for proposal in suggestion.get("proposals", []):
            if proposal.get("kind") != "new_edge":
                continue
            rel = proposal.get("rel")
            if rel not in ALLOWED_EDGE_TYPES:
                continue
            from_id = proposal.get("from")
            to_id = proposal.get("to")
            if not from_id or not to_id:
                continue
            from_id = draft_id_map.get(from_id, from_id)
            to_id = draft_id_map.get(to_id, to_id)

            edge_id, edge_counter = next_edge_id(existing_edges, edge_counter)
            edge = {
                "id": edge_id,
                "from": from_id,
                "to": to_id,
                "rel": rel,
                "weight": proposal.get("weight"),
                "rationale": proposal.get("rationale", ""),
                "visibility": "private",
                "created_at": now_iso(),
                "created_from": "suggestion",
            }
            existing_edges.append(edge)
            applied_any = True

        if applied_any:
            suggestion["status"] = "applied"
            suggestion["applied_at"] = now_iso()
            applied_ids.append(suggestion.get("id", ""))

    if applied_ids:
        write_jsonl_lines(EDGES_PATH, existing_edges)
        write_jsonl_lines(SUGGESTIONS_PATH, suggestions)

    return applied_ids


def approve_suggestion(suggestion_id: str) -> Optional[str]:
    suggestions = load_jsonl(SUGGESTIONS_PATH)
    if not suggestions:
        return None
    for idx, suggestion in enumerate(suggestions):
        if suggestion.get("id") == suggestion_id:
            suggestion["status"] = "approved"
            suggestion["approved_at"] = now_iso()
            suggestions[idx] = suggestion
            write_jsonl_lines(SUGGESTIONS_PATH, suggestions)
            return suggestion_id
    return None


def approve_latest_suggestion() -> Optional[str]:
    suggestions = load_jsonl(SUGGESTIONS_PATH)
    if not suggestions:
        return None
    return approve_suggestion(suggestions[-1].get("id"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply approved suggestions.")
    parser.add_argument("--approve-latest", action="store_true")
    args = parser.parse_args()

    if args.approve_latest:
        suggestion_id = approve_latest_suggestion()
        if suggestion_id:
            print(f"Approved suggestion: {suggestion_id}")

    applied = apply_approved_suggestions()
    if applied:
        print(f"Applied suggestions: {', '.join(applied)}")
    else:
        print("No approved suggestions to apply.")


if __name__ == "__main__":
    main()
