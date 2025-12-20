import difflib
import re
from typing import Dict, List

RULE_NAME = "overlap_merge"


def _normalize_text(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value


def _sequence_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _jaccard(a: List[str], b: List[str]) -> float:
    if not a or not b:
        return 0.0
    set_a = {item.strip().lower() for item in a if item}
    set_b = {item.strip().lower() for item in b if item}
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def find_candidates(
    nodes: List[Dict[str, object]],
    threshold: float,
    allow_cross_type: bool = False,
) -> List[Dict[str, object]]:
    candidates: List[Dict[str, object]] = []
    total = len(nodes)
    for i in range(total):
        node_a = nodes[i]
        title_a = _normalize_text(str(node_a.get("title") or ""))
        summary_a = _normalize_text(str(node_a.get("summary") or ""))
        for j in range(i + 1, total):
            node_b = nodes[j]
            if not allow_cross_type and node_a.get("type") != node_b.get("type"):
                continue

            title_b = _normalize_text(str(node_b.get("title") or ""))
            summary_b = _normalize_text(str(node_b.get("summary") or ""))

            title_sim = _sequence_ratio(title_a, title_b)
            summary_sim = _sequence_ratio(summary_a, summary_b)
            tag_sim = _jaccard(
                node_a.get("tags") or [],
                node_b.get("tags") or [],
            )

            score = 0.6 * title_sim + 0.3 * summary_sim + 0.1 * tag_sim

            if score < threshold:
                continue

            if not (
                title_sim >= 0.92
                or summary_sim >= 0.85
                or tag_sim >= 0.5
            ):
                continue

            rationale = (
                "overlap detected: title_sim={:.2f}, summary_sim={:.2f}, "
                "tag_sim={:.2f}".format(title_sim, summary_sim, tag_sim)
            )
            candidates.append(
                {
                    "rule": RULE_NAME,
                    "a_id": node_a.get("id"),
                    "b_id": node_b.get("id"),
                    "score": score,
                    "rationale": rationale,
                    "details": {
                        "title_similarity": title_sim,
                        "summary_similarity": summary_sim,
                        "tag_overlap": tag_sim,
                    },
                }
            )

    return candidates
