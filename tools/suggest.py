import argparse
import json
import os
import re
import sys
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional convenience
    load_dotenv = None

try:
    import yaml
except ImportError as exc:  # pragma: no cover - hard dependency
    raise SystemExit("pyyaml is required. Install with: pip install pyyaml") from exc

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover - optional, fallback to heuristic
    OpenAI = None

ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
INBOX_DIR = MIND_DIR / "inbox"
DRAFTS_DIR = INBOX_DIR / "drafts"
THOUGHTS_PATH = INBOX_DIR / "thoughts.jsonl"
SUGGESTIONS_PATH = INBOX_DIR / "suggestions.jsonl"

ALLOWED_NODE_TYPES = [
    "mental_model",
    "concept",
    "heuristic",
    "principle",
    "bias",
    "case_study",
    "person",
    "book",
    "question",
]

ALLOWED_EDGE_TYPES = [
    "supports",
    "contradicts",
    "depends_on",
    "amplifies",
    "special_case_of",
    "often_confused_with",
]

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_PROVIDER = "openai"
DEFAULT_TEMPERATURE = 0.2

STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "but",
    "if",
    "then",
    "when",
    "because",
    "of",
    "in",
    "on",
    "to",
    "for",
    "with",
    "by",
    "is",
    "are",
    "was",
    "were",
    "be",
    "as",
    "at",
    "it",
    "this",
    "that",
    "these",
    "those",
    "from",
    "into",
    "over",
    "under",
    "you",
    "your",
    "we",
    "they",
    "their",
    "our",
}


@dataclass
class SuggestionResult:
    thought: Dict[str, Any]
    suggestion: Dict[str, Any]
    draft_paths: List[str]

@dataclass
class LlmConfig:
    provider: str
    model: str
    base_url: Optional[str]
    temperature: float
    api_key: Optional[str]


def ensure_dirs() -> None:
    for path in (MIND_DIR, NODES_DIR, INBOX_DIR, DRAFTS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9\s_-]", "", value)
    value = re.sub(r"[\s_-]+", "_", value).strip("_")
    return value or "node"


def split_frontmatter(text: str) -> Optional[Dict[str, Any]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw = "\n".join(lines[1:idx])
            try:
                data = yaml.safe_load(raw) or {}
            except yaml.YAMLError:
                return None
            return data
    return None


def parse_float(value: Optional[str], default: float) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def resolve_llm_config(
    model: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    temperature: Optional[float] = None,
) -> LlmConfig:
    if load_dotenv:
        load_dotenv()

    resolved_provider = provider or os.getenv("LATTICEWORK_PROVIDER") or DEFAULT_PROVIDER
    resolved_model = (
        model
        or os.getenv("LATTICEWORK_MODEL")
        or os.getenv("OPENAI_MODEL")
        or DEFAULT_MODEL
    )
    resolved_base_url = (
        base_url
        or os.getenv("LATTICEWORK_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or os.getenv("OPENAI_API_BASE")
    )
    if resolved_base_url:
        resolved_base_url = resolved_base_url.strip() or None

    resolved_temperature = (
        temperature
        if temperature is not None
        else parse_float(os.getenv("LATTICEWORK_TEMPERATURE"), DEFAULT_TEMPERATURE)
    )
    api_key = os.getenv("LATTICEWORK_API_KEY") or os.getenv("OPENAI_API_KEY")

    return LlmConfig(
        provider=resolved_provider,
        model=resolved_model,
        base_url=resolved_base_url,
        temperature=resolved_temperature,
        api_key=api_key,
    )


def load_canonical_nodes() -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    if not NODES_DIR.exists():
        return nodes
    for path in NODES_DIR.glob("*.md"):
        frontmatter = split_frontmatter(path.read_text(encoding="utf-8"))
        if not frontmatter:
            continue
        node_id = frontmatter.get("id")
        title = frontmatter.get("title")
        if not node_id or not title:
            continue
        nodes.append(
            {
                "id": node_id,
                "title": title,
                "type": frontmatter.get("type"),
                "summary": frontmatter.get("summary"),
                "tags": frontmatter.get("tags", []),
            }
        )
    return nodes


def write_jsonl(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=True) + "\n")


def extract_keywords(text: str, limit: int = 5) -> List[str]:
    words = re.findall(r"[a-zA-Z]{4,}", text.lower())
    counts: Dict[str, int] = {}
    for word in words:
        if word in STOPWORDS:
            continue
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ranked[:limit]]


def build_fallback_payload(text: str, existing_nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    sentence = text.strip().split(".")[0].strip()
    if not sentence:
        sentence = "Untitled model"
    title_words = sentence.split()[:6]
    title = " ".join(title_words).title()
    summary = sentence
    tags = extract_keywords(text)

    payload = {
        "new_nodes": [
            {
                "temp_id": "new_1",
                "type": "mental_model",
                "title": title,
                "summary": summary,
                "mechanism": "Incentives and constraints shape repeated outcomes.",
                "predictions": [
                    "Similar conditions produce similar behavior over time."
                ],
                "signals": [
                    "Repeated patterns appear when the same incentives persist."
                ],
                "anti_signals": [
                    "Outcomes are driven by one-off shocks or random noise."
                ],
                "actions": [
                    "Change the incentives or constraints to change the outcome."
                ],
                "failure_modes": [
                    "Over-attributes causality without enough evidence."
                ],
                "tags": tags,
                "visibility": "private",
            }
        ],
        "new_edges": [],
        "attach_examples": [],
    }

    if existing_nodes:
        # Keep the fallback conservative; no edges without a strong signal.
        payload["attach_examples"] = [
            {
                "target_node": existing_nodes[0]["id"],
                "note": "Potentially related to this thought; review manually.",
            }
        ]
    return payload


def call_llm(
    text: str,
    existing_nodes: List[Dict[str, Any]],
    config: LlmConfig,
) -> Optional[Dict[str, Any]]:
    if OpenAI is None:
        return None

    if config.provider not in ("openai", "openai-compatible"):
        return None

    if not config.api_key:
        return None

    client_args: Dict[str, Any] = {"api_key": config.api_key}
    if config.base_url:
        client_args["base_url"] = config.base_url
    client = OpenAI(**client_args)
    nodes_context = [
        {"id": node["id"], "title": node["title"], "type": node.get("type")}
        for node in existing_nodes
    ]

    system = (
        "You are a careful information architect. "
        "Extract Latticework mental models and relationships. "
        "Return JSON only."
    )
    user = {
        "instructions": {
            "allowed_node_types": ALLOWED_NODE_TYPES,
            "allowed_edge_types": ALLOWED_EDGE_TYPES,
            "requirements": [
                "If you propose a new node, include summary, mechanism, predictions, actions.",
                "Use temp_id fields to reference new nodes in edges.",
                "Keep outputs concise and strictly JSON.",
            ],
        },
        "existing_nodes": nodes_context,
        "thought": text,
        "schema": {
            "new_nodes": [
                {
                    "temp_id": "new_1",
                    "type": "mental_model",
                    "title": "",
                    "summary": "",
                    "mechanism": "",
                    "predictions": [""],
                    "signals": [""],
                    "anti_signals": [""],
                    "actions": [""],
                    "failure_modes": [""],
                    "tags": [""],
                    "visibility": "private",
                }
            ],
            "new_edges": [
                {
                    "from": "mm_000001",
                    "to": "mm_000002",
                    "rel": "supports",
                    "rationale": "",
                    "weight": 0.7,
                }
            ],
            "attach_examples": [
                {
                    "target_node": "mm_000001",
                    "note": "",
                }
            ],
        },
    }

    response = client.chat.completions.create(
        model=config.model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user)},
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


def build_frontmatter(node: Dict[str, Any], node_id: str) -> str:
    frontmatter = {
        "id": node_id,
        "type": node.get("type", "mental_model"),
        "title": node.get("title", "Untitled"),
        "summary": node.get("summary", ""),
        "mechanism": node.get("mechanism", ""),
        "predictions": node.get("predictions", []),
        "signals": node.get("signals", []),
        "anti_signals": node.get("anti_signals", []),
        "actions": node.get("actions", []),
        "failure_modes": node.get("failure_modes", []),
        "tags": node.get("tags", []),
        "visibility": node.get("visibility", "private"),
        "status": "draft",
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    yaml_block = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=False)
    return f"---\n{yaml_block}---\n"


def create_drafts(payload: Dict[str, Any]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for node in payload.get("new_nodes", []):
        temp_id = node.get("temp_id")
        if not temp_id:
            continue
        base = slugify(node.get("title", "draft"))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        suffix = uuid.uuid4().hex[:6]
        draft_id = f"draft_{stamp}_{base}_{suffix}"
        filename = f"{draft_id}.md"
        path = DRAFTS_DIR / filename
        frontmatter = build_frontmatter(node, draft_id)
        body = "\n## Notes\n\n"
        path.write_text(frontmatter + body, encoding="utf-8")
        mapping[temp_id] = draft_id
    return mapping


def suggest_from_text(
    text: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    temperature: Optional[float] = None,
    use_llm: bool = True,
) -> SuggestionResult:
    ensure_dirs()
    existing_nodes = load_canonical_nodes()

    payload = None
    config = None
    if use_llm:
        config = resolve_llm_config(
            model=model,
            provider=provider,
            base_url=base_url,
            temperature=temperature,
        )
        payload = call_llm(text=text, existing_nodes=existing_nodes, config=config)

    created_from = "llm"
    if payload is None:
        payload = build_fallback_payload(text, existing_nodes)
        created_from = "fallback"

    temp_map = create_drafts(payload)

    proposals: List[Dict[str, Any]] = []
    for node in payload.get("new_nodes", []):
        temp_id = node.get("temp_id")
        draft_id = temp_map.get(temp_id)
        if not draft_id:
            continue
        proposals.append(
            {
                "kind": "new_node_draft",
                "draft_id": draft_id,
                "draft_path": str(DRAFTS_DIR / f"{draft_id}.md"),
                "confidence": node.get("confidence", 0.6),
                "note": "Draft created from thought.",
            }
        )

    for edge in payload.get("new_edges", []):
        from_id = temp_map.get(edge.get("from"), edge.get("from"))
        to_id = temp_map.get(edge.get("to"), edge.get("to"))
        if not from_id or not to_id:
            continue
        rel = edge.get("rel")
        if rel not in ALLOWED_EDGE_TYPES:
            continue
        proposals.append(
            {
                "kind": "new_edge",
                "from": from_id,
                "to": to_id,
                "rel": rel,
                "weight": edge.get("weight", 0.6),
                "rationale": edge.get("rationale", ""),
                "confidence": edge.get("confidence", 0.6),
            }
        )

    for example in payload.get("attach_examples", []):
        target = example.get("target_node")
        if not target:
            continue
        proposals.append(
            {
                "kind": "attach_example",
                "target_node": target,
                "note": example.get("note", ""),
                "confidence": example.get("confidence", 0.5),
            }
        )

    thought_id = f"t_{datetime.now(timezone.utc).strftime('%Y-%m-%d_%H%M%S')}"
    thought = {
        "id": thought_id,
        "ts": now_iso(),
        "text": text,
        "context": {},
        "visibility": "private",
    }
    write_jsonl(THOUGHTS_PATH, thought)

    suggestion = {
        "id": f"s_{datetime.now(timezone.utc).strftime('%Y-%m-%d_%H%M%S')}",
        "ts": now_iso(),
        "thought_id": thought_id,
        "proposals": proposals,
        "status": "pending",
        "created_from": created_from,
    }
    if created_from == "llm" and config is not None:
        suggestion["llm"] = {
            "provider": config.provider,
            "model": config.model,
            "base_url": config.base_url,
            "temperature": config.temperature,
        }
    write_jsonl(SUGGESTIONS_PATH, suggestion)

    draft_paths = [item["draft_path"] for item in proposals if item["kind"] == "new_node_draft"]
    return SuggestionResult(thought=thought, suggestion=suggestion, draft_paths=draft_paths)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Latticework suggestions from text.")
    parser.add_argument("--text", help="Thought text to process.")
    parser.add_argument("--text-file", help="Path to a file containing thought text.")
    parser.add_argument("--model", default=None, help="Override model (env or default if omitted).")
    parser.add_argument("--provider", default=None, help="Override provider (openai/openai-compatible).")
    parser.add_argument("--base-url", default=None, help="Override base URL for compatible APIs.")
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--no-llm", action="store_true", help="Skip LLM and use fallback.")
    args = parser.parse_args()

    if args.text_file:
        text = Path(args.text_file).read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read().strip()

    if not text:
        raise SystemExit("No text provided.")

    result = suggest_from_text(
        text=text,
        model=args.model,
        provider=args.provider,
        base_url=args.base_url,
        temperature=args.temperature,
        use_llm=not args.no_llm,
    )
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
