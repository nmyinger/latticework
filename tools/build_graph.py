import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
EDGES_PATH = MIND_DIR / "edges" / "edges.jsonl"
TREES_DIR = MIND_DIR / "trees"
BUILD_DIR = ROOT / "build"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def load_nodes() -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    if not NODES_DIR.exists():
        return nodes
    for path in NODES_DIR.glob("*.md"):
        frontmatter, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        if not frontmatter:
            continue
        node_id = frontmatter.get("id")
        if not node_id:
            continue
        nodes.append(frontmatter)
    return nodes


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


def load_trees() -> List[Dict[str, Any]]:
    trees: List[Dict[str, Any]] = []
    if not TREES_DIR.exists():
        return trees
    for path in TREES_DIR.glob("*.yml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data:
            trees.append(data)
    return trees


def node_to_graph(node: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": node.get("id"),
        "type": node.get("type"),
        "title": node.get("title"),
        "summary": node.get("summary"),
        "mechanism": node.get("mechanism"),
        "predictions": node.get("predictions", []),
        "signals": node.get("signals", []),
        "anti_signals": node.get("anti_signals", []),
        "actions": node.get("actions", []),
        "failure_modes": node.get("failure_modes", []),
        "tags": node.get("tags", []),
        "power_law_relevance": node.get("power_law_relevance"),
        "confidence": node.get("confidence"),
        "visibility": node.get("visibility", "private"),
    }


def edge_to_graph(edge: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": edge.get("id"),
        "from": edge.get("from"),
        "to": edge.get("to"),
        "rel": edge.get("rel"),
        "weight": edge.get("weight"),
        "rationale": edge.get("rationale"),
        "visibility": edge.get("visibility", "private"),
    }


def filter_public(
    nodes: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    trees: List[Dict[str, Any]],
) -> Dict[str, Any]:
    public_nodes = [node for node in nodes if node.get("visibility") == "public"]
    public_ids = {node["id"] for node in public_nodes}

    public_edges = [
        edge
        for edge in edges
        if edge.get("visibility") == "public"
        and edge.get("from") in public_ids
        and edge.get("to") in public_ids
    ]

    public_trees = [tree for tree in trees if tree.get("visibility") == "public"]

    return {
        "nodes": public_nodes,
        "edges": public_edges,
        "trees": public_trees,
    }


def build_graph(output_dir: Path = BUILD_DIR) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)

    raw_nodes = load_nodes()
    raw_edges = load_edges()
    raw_trees = load_trees()

    node_ids = {node.get("id") for node in raw_nodes if node.get("id")}
    valid_edges = []
    invalid_edges = []
    for edge in raw_edges:
        if edge.get("from") in node_ids and edge.get("to") in node_ids:
            valid_edges.append(edge)
        else:
            invalid_edges.append(edge)

    graph = {
        "meta": {"generated_at": now_iso(), "version": "0.1"},
        "nodes": [node_to_graph(node) for node in raw_nodes],
        "edges": [edge_to_graph(edge) for edge in valid_edges],
        "trees": raw_trees,
    }

    if invalid_edges:
        print(f"Warning: {len(invalid_edges)} edges reference missing nodes and were skipped.")

    public = filter_public(graph["nodes"], graph["edges"], graph["trees"])
    public_graph = {
        "meta": graph["meta"],
        "nodes": public["nodes"],
        "edges": public["edges"],
        "trees": public["trees"],
    }

    (output_dir / "graph.json").write_text(
        json.dumps(graph, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    (output_dir / "graph.public.json").write_text(
        json.dumps(public_graph, ensure_ascii=True, indent=2), encoding="utf-8"
    )

    return graph


def main() -> None:
    parser = argparse.ArgumentParser(description="Build graph artifacts from canonical nodes and edges.")
    parser.add_argument("--output-dir", default=str(BUILD_DIR))
    args = parser.parse_args()

    graph = build_graph(output_dir=Path(args.output_dir))
    print(
        f"Built graph with {len(graph['nodes'])} nodes, "
        f"{len(graph['edges'])} edges, {len(graph['trees'])} trees."
    )


if __name__ == "__main__":
    main()
