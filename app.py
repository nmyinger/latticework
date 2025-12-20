import json
from pathlib import Path
from types import SimpleNamespace

import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
from pyvis.network import Network

from tools.apply_suggestions import approve_suggestion, apply_approved_suggestions
from tools.build_graph import build_graph
from tools.graph_cleanup import run_cleanup
from tools.suggest import suggest_from_text


ROOT = Path(__file__).resolve().parent
CLEANUP_LOG = ROOT / "mind" / "cleanup" / "cleanup_log.jsonl"


def read_last_cleanup_entry() -> dict | None:
    if not CLEANUP_LOG.exists():
        return None
    last_line = None
    with CLEANUP_LOG.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last_line = line
    if not last_line:
        return None
    try:
        return json.loads(last_line)
    except json.JSONDecodeError:
        return None


def run_graph_cleanup() -> None:
    args = SimpleNamespace(
        rule="overlap_merge",
        threshold=0.84,
        allow_cross_type=False,
        dry_run=False,
        max_merges=None,
    )
    run_cleanup(args)


def render_graph(graph_path: Path, output_path: Path) -> None:
    if not graph_path.exists():
        raise FileNotFoundError(f"Missing graph file: {graph_path}")
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    net = Network(height="800px", width="100%", directed=True, bgcolor="#111111", font_color="white")
    for node in graph.get("nodes", []):
        label = node.get("title") or node.get("id")
        net.add_node(
            node.get("id"),
            label=label,
            title=node.get("summary") or "",
            group=node.get("type") or "node",
        )
    for edge in graph.get("edges", []):
        net.add_edge(edge.get("from"), edge.get("to"), label=edge.get("rel") or "")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    net.save_graph(str(output_path))


def main() -> None:
    load_dotenv()
    st.set_page_config(layout="wide")
    st.title("Latticework Graph")

    st.sidebar.title("Input document")
    input_method = st.sidebar.radio(
        "Choose an input method:",
        ["Upload txt", "Input text"],
    )

    auto_apply = st.sidebar.toggle("Auto-apply suggestions", value=True)

    text = ""
    if input_method == "Upload txt":
        uploaded_file = st.sidebar.file_uploader(label="Upload file", type=["txt"])
        if uploaded_file is not None:
            text = uploaded_file.read().decode("utf-8")
    else:
        text = st.sidebar.text_area("Input text", height=300)

    if st.sidebar.button("Generate Graph", disabled=not text.strip()):
        with st.spinner("Running cleanup and pipeline..."):
            run_graph_cleanup()

            result = suggest_from_text(text)
            if auto_apply:
                approved_id = approve_suggestion(result.suggestion.get("id"))
                if not approved_id:
                    st.warning("Could not auto-approve the latest suggestion.")
                applied = apply_approved_suggestions()
            else:
                applied = []

            graph = build_graph()
            graph_path = ROOT / "build" / "graph.json"
            html_path = ROOT / "build" / "graph.html"
            render_graph(graph_path, html_path)

        st.success("Graph updated.")
        st.write("Suggestion created:", result.suggestion.get("id"))
        if auto_apply:
            st.write("Applied suggestions:", applied or "none")
        else:
            st.info("Suggestion is pending; auto-apply is off.")

        cleanup_entry = read_last_cleanup_entry()
        if cleanup_entry:
            action = cleanup_entry.get("action")
            if action in ("merge", "merge_preview"):
                st.info(
                    f"Cleanup: {action} {cleanup_entry.get('merged_node_ids')} -> "
                    f"{cleanup_entry.get('primary_node_id')} (id {cleanup_entry.get('id')})"
                )
                if cleanup_entry.get("undo_available"):
                    st.code(f"python tools/graph_cleanup.py --undo {cleanup_entry.get('id')}")

        components.html(html_path.read_text(encoding="utf-8"), height=900, scrolling=True)
    else:
        st.info("Provide input and click Generate Graph to build the view.")


if __name__ == "__main__":
    main()
