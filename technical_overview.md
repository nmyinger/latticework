# Project: Latticework

A personal knowledge system for mental models, with a curated canonical graph, decision trees, and an AI assisted capture and organization loop. Output is a browsable graph view and a product ready dataset.

---

## 0. Goals

### Primary goals

* Capture thoughts fast with low friction.
* Convert raw thoughts into a clean, structured latticework.
* Keep everything machine readable and versionable.
* Render as an interactive graph UI (bubbles + lines + reading pane).
* Add decision trees that reference mental models (Buffett style filters).
* Enable AI assisted routing: new thoughts find correct neighbors.
* Enable later training: export a high quality dataset of claims, edges, traces.

### Non goals

* Perfect “true” power law detection in data. We care about decisions.
* Full autonomous edits. The system suggests, you approve.

---

## 0.5 Operating approach

* Canonical files (nodes, edges, trees) are the source of truth.
* Graph JSON and search index files are build artifacts, rebuilt as needed.
* Use progressive formalization: capture -> structured draft -> canon -> compiled graph.
* Start with heuristic suggestions and search; add embeddings and UI polish later.

---

## 1. Core concept: two layer storage

### Layer A: Capture stream (append only)

Raw thoughts as you write them. Minimal structure. Never delete.

### Layer B: Canonical graph (curated)

Clean nodes + typed edges + decision trees. This is what gets published and productized.
This is the source of truth; build outputs and UI views are derived from it.

This separation is what keeps the system scalable.

---

## 2. Data model

### 2.1 Node types

You will have multiple node types in the same graph.

* `mental_model`
* `concept`
* `heuristic`
* `principle`
* `bias`
* `case_study` (real examples)
* `person` (optional)
* `book` (optional)
* `decision_tree` (stored separately but compiled into graph)
* `question` (optional for Socratic nodes)

You can start with just `mental_model` + `case_study`.

### 2.2 Edge types

Keep edge types small and consistent.

Knowledge edges:

* `supports`
* `contradicts`
* `depends_on`
* `amplifies` (for lollapalooza stacking)
* `special_case_of`
* `often_confused_with`

Decision flow edges (only inside trees):

* `if_yes`
* `if_no`
* `next`
* `stop`

### 2.3 Required fields for product viability

Every mental model must have:

* a one sentence claim
* at least one prediction or testable signal
* at least one action you take because of it
* links to at least two neighbors (after the first month)

That prevents it becoming quote soup.

---

## 3. File formats and directory layout

### 3.1 Repository layout

```
latticework/
  mind/
    nodes/
      mm_000001_relationship_archetypes.md
      mm_000002_compounding_ledger.md
      cs_000101_partner_misalignment_2025.md
    edges/
      edges.jsonl
    trees/
      tree_bet_selection_v1.yml
      tree_client_selection_v1.yml
    inbox/
      thoughts.jsonl
      suggestions.jsonl
      drafts/
        mm_draft_2025-12-19_0004.md
  build/
    graph.json
    graph.public.json
    search_index.json
  tools/
    ingest.py
    suggest.py
    build_graph.py
    serve_api.py
  app/
    web/  (Next.js or React)
  README.md
  LICENSE
```

### 3.2 Canonical node format: Markdown + YAML frontmatter

One file per node.

Example `mind/nodes/mm_000001_relationship_archetypes.md`

```md
---
id: mm_000001
type: mental_model
title: Relationship archetypes
summary: Long relationships stabilize as parent-child, boss-assistant, or equal partners. Mismatch breaks them.
mechanism: Role expectations + incentives + power balance shape behavior.
predictions:
  - Persistent conflict appears when each party assumes a different role category.
signals:
  - Repeated “same argument” pattern across meetings.
anti_signals:
  - One-time conflict caused by external stress.
actions:
  - Name the relationship type explicitly early.
  - If misaligned, renegotiate structure or exit.
failure_modes:
  - Oversimplifies nuanced relationships.
tags: [relationships, incentives, coordination, trust]
aliases: [relationship roles]
power_law_relevance: 1     # 0-3
confidence: medium         # low|medium|high
visibility: private        # private|public
created_at: 2025-12-19
updated_at: 2025-12-19
sources:
  - kind: personal
    ref: field_notes_2025
---

## Notes
Concrete examples, stories, refinements.
```

### 3.3 Edges format: JSONL append only

`mind/edges/edges.jsonl`

Each line:

```json
{"id":"e_00000001","from":"mm_000001","to":"mm_000010","rel":"supports","weight":0.7,"rationale":"Role clarity reduces principal-agent friction.","visibility":"private","created_at":"2025-12-19","created_from":"manual"}
```

Fields:

* `id` stable
* `from`, `to` node ids
* `rel` in allowed set
* `weight` 0..1 optional but useful
* `rationale` short text
* `visibility`
* `created_from`: `manual | suggestion | import`

### 3.4 Thought capture format: JSONL

`mind/inbox/thoughts.jsonl`

Each line:

```json
{"id":"t_2025-12-19_0001","ts":"2025-12-19T21:10:00-05:00","text":"Conflict repeats when people think they are equals but one expects deference.","context":{"domain":"Altitude","situation":"partner discussion","location":"Boston"},"visibility":"private"}
```

### 3.5 Suggestions format: JSONL

`mind/inbox/suggestions.jsonl`

Each line is a proposed action:

```json
{
  "id":"s_2025-12-19_0001",
  "ts":"2025-12-19T21:11:00-05:00",
  "thought_id":"t_2025-12-19_0001",
  "proposals":[
    {"kind":"attach_example","target_node":"mm_000001","confidence":0.78,"note":"Matches relationship archetypes."},
    {"kind":"new_edge","from":"mm_000001","to":"mm_000020","rel":"supports","confidence":0.61,"rationale":"Role mismatch maps to principal-agent issues."},
    {"kind":"new_node_draft","draft_path":"mind/inbox/drafts/mm_draft_2025-12-19_0004.md","confidence":0.55}
  ],
  "status":"pending"
}
```

### 3.6 Decision tree format: YAML

Stored in `mind/trees/*.yml`, compiled later.

Example `mind/trees/tree_bet_selection_v1.yml`

```yaml
id: tree_bet_selection_v1
title: Bet selection for power law payouts
version: 1
visibility: private
start: q1
context_tags: [money, powerlaw, strategy]

nodes:
  q1:
    type: question
    text: "Is the downside clearly capped and survivable?"
    references: [mm_000050_barbell, mm_000060_risk]
    yes: q2
    no: stop_pass

  q2:
    type: question
    text: "Is upside uncapped or at least 10x?"
    references: [mm_000070_convexity]
    yes: q3
    no: stop_pass

  q3:
    type: question
    text: "Is there leverage (code, media, capital, distribution) that scales non-linearly?"
    references: [mm_000080_leverage]
    yes: q4
    no: stop_pass

  q4:
    type: question
    text: "Can we get strong feedback in days or weeks?"
    references: [mm_000090_fast_feedback]
    yes: action_run_experiment
    no: stop_hold

  action_run_experiment:
    type: action
    text: "Run a small experiment with a clear metric and expiry date."
    references: [mm_000100_experimentation]
    next: stop_hold

  stop_pass:
    type: stop
    decision: PASS
    text: "Do not allocate meaningful time or capital."

  stop_hold:
    type: stop
    decision: HOLD
    text: "Keep on watchlist. Revisit when feedback becomes faster or leverage appears."
```

---

## 4. The AI assisted organization loop

### 4.1 What “automatic” means here

* The system can suggest neighbors, edges, and node updates.
* The system does not directly mutate canonical files unless you approve.

### 4.2 Suggestion pipeline

For each new thought:

1. Candidate neighbor retrieval

* lexical: title, aliases, tags keyword overlap
* semantic: embeddings similarity against node text (summary + mechanism + predictions + actions + notes)

2. Proposal generation

* attach thought as example to top node(s)
* propose new edge(s) between nodes if confidence high
* propose a new node draft if no node matches above threshold

3. Write to `suggestions.jsonl`

* you approve by changing status or running an “apply” command

### 4.3 Minimal implementation choice

Start with lexical-only matching; add embeddings once the corpus is large enough to justify it.

* Store embeddings in a local sqlite db or a simple `embeddings.parquet`.
* Use cosine similarity.

You can start without a vector DB. Add pgvector later if you want scale.

---

## 5. Build pipeline: compile the graph for the product

A build step reads:

* `mind/nodes/*.md`
* `mind/edges/edges.jsonl`
* `mind/trees/*.yml`

These outputs are derived artifacts, regenerated from canonical files.

And outputs:

* `build/graph.json` full
* `build/graph.public.json` filtered by `visibility=public`
* `build/search_index.json` for fast search

### 5.1 Compiled graph schema

`build/graph.json`

```json
{
  "meta": {"generated_at":"2025-12-19T22:00:00-05:00","version":"0.1"},
  "nodes": [
    {"id":"mm_000001","type":"mental_model","title":"Relationship archetypes","summary":"...","tags":["relationships"],"power_law_relevance":1,"confidence":"medium","visibility":"private"}
  ],
  "edges": [
    {"id":"e_00000001","from":"mm_000001","to":"mm_000010","rel":"supports","weight":0.7,"visibility":"private"}
  ],
  "trees": [
    {"id":"tree_bet_selection_v1","title":"Bet selection for power law payouts","nodes":[...]}
  ]
}
```

---

## 6. Product UI architecture

### 6.1 MVP UI

Single page app with 3 panes:

* Left: search, filters, playbooks/trees list
* Center: graph (bubbles + lines)
* Right: node details (render markdown)

Core interactions:

* click node highlights neighbors
* click edge shows rationale
* click a tree shows step by step flow
* “follow path” mode: walk a chain like a story

### 6.2 Graph rendering options

* Cytoscape.js (practical)
* D3 force graph (more custom)
* Sigma.js (nice for graphs)

MVP pick: Cytoscape.js for speed.

### 6.3 Public vs private

The UI reads `graph.public.json` for public site.
Private UI reads full `graph.json` behind auth.

---

## 7. API and services

### 7.1 Minimal setup

You can ship V1 as static:

* build JSON files
* static web app reads them

### 7.2 When you need an API

Add API for:

* capture thoughts from mobile
* generate suggestions server side
* user accounts and personalization

Recommended backend:

* FastAPI (Python)
* SQLite for MVP, Postgres later
* object storage for node files only if you stop using Git

Endpoints (minimal):

* `POST /thoughts` append to thoughts.jsonl or DB
* `GET /graph/public`
* `GET /node/:id`
* `POST /suggest` generate suggestions for a thought
* `POST /apply_suggestion` commits updates to canonical store

---

## 8. Decision tree integration “Buffett style”

The trees are your procedural layer.
They reference your mental model nodes by id.

Key features:

* Every question node references the mental models that justify it.
* Every tree logs a “decision trace” when used.

Decision trace format (JSONL):

```json
{
  "id":"dt_2026-01-04_0003",
  "ts":"2026-01-04T10:30:00-05:00",
  "tree_id":"tree_bet_selection_v1",
  "inputs":{"bet_name":"X","context":"..."},
  "path":["q1:yes","q2:yes","q3:no","stop_pass"],
  "outcome":"PASS",
  "notes":"No distribution edge yet."
}
```

Those traces become training data later.

---

## 9. Training readiness: how you export datasets

You want supervised style artifacts.
You get them by storing structure now.

Exports:

1. `nodes_dataset.jsonl`

* id, title, summary, mechanism, predictions, actions, tags

2. `edges_dataset.jsonl`

* from, to, rel, rationale, weight

3. `thought_to_node_labels.jsonl`

* thought_id, node_id, label_type (example, update, contradicts), confidence, approved

4. `decision_traces.jsonl`

* tree_id, path, outcome

That enables:

* neighbor prediction
* edge type classification
* auto draft generation
* playbook recommendation

---

## 10. Governance and quality rules

### 10.1 Quality gates

* A node must have: summary, mechanism, actions
* No orphan nodes after the first month
* New nodes must link to ≥2 existing nodes unless explicitly “seed”

### 10.2 Versioning

* Git is the simplest, strongest base.
* All edits are PRs, even if it is just you.
* Suggestions become commits with clear messages.

### 10.3 Privacy model

Per node and per edge:

* `visibility: private|public`

Build pipeline produces `graph.public.json` by filtering.

---

## 11. Implementation plan

### Phase 1: Canon foundation (1–2 weekends)

* Create repo + folder structure
* Define node template
* Add simple validation rules for required fields
* Write 30 starter nodes and connect them manually
* Implement `build_graph.py` to compile graph JSON and search index

### Phase 2: Capture + suggest (next)

* Implement `ingest.py` to append to thoughts.jsonl
* Implement `suggest.py` with:

  * simple keyword match first
  * embeddings later
* Write suggestions.jsonl
* Manual approval workflow

### Phase 3: Decision trees

* Add tree YAML format
* Render trees in UI
* Add decision trace logging

### Phase 4: Public product

* Build and publish the web UI reading `graph.public.json`
* Add SEO: one page per node
* Add “paths” and curated playbooks

---

## 12. Tooling notes

* Authoring nodes: markdown editor, Obsidian, VS Code
* Graph viewer: Next.js + Cytoscape
* Python tools: pandas, pyyaml, markdown parser
* Optional embeddings: any embedding model you choose later

---

## 13. What “done” looks like

* You can write a thought in 10 seconds.
* Within 1 minute, it becomes linked to the right neighbors (as a suggestion).
* Your map grows daily, stays clean, and becomes publishable.
* Trees let you act quickly with consistent filters.
* The public latticework compounds attention, trust, and deal flow.
