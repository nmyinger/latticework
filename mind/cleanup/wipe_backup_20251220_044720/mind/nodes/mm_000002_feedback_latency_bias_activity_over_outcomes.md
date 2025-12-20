---
id: mm_000002
type: mental_model
title: Feedback Latency Bias (Activity Over Outcomes)
summary: When outcome feedback is delayed or low-resolution, teams drift toward optimizing
  visible activity/output rather than true outcomes/quality.
mechanism: Slow or noisy feedback increases uncertainty about what works; people substitute
  proxy signals (busyness, output volume, status updates). Without rapid error-correction,
  quality drift accumulates while activity appears to improve.
predictions:
- Longer feedback cycles correlate with higher output metrics but weaker outcome/quality
  metrics.
- Teams with only periodic status signals will show more scope creep and rework once
  real outcomes are measured.
- Shortening feedback cycles increases hypothesis clarity and reduces variance in
  quality.
signals:
- Weekly status updates are the primary performance signal.
- Rising throughput with stagnant/declining customer or quality metrics.
- Late discovery of defects/misalignment (end-of-cycle surprises).
anti_signals:
- Near-real-time outcome telemetry and frequent customer validation.
- Stable or improving quality alongside increased output.
actions:
- Shorten feedback cycles (ship smaller, measure sooner).
- Define a lead metric tied to outcomes (not activity) and review deltas weekly.
- Require explicit hypotheses for work items and close the loop with post-measurement
  reviews.
failure_modes:
- Over-optimizing for speed can reduce reflection and increase local maxima.
- Choosing a lead metric that is still a proxy can recreate activity bias.
tags:
- feedback
- metrics
- execution
- quality
visibility: private
created_at: '2025-12-20T03:58:09.253047+00:00'
updated_at: '2025-12-20T03:58:13.445135+00:00'
---

## Notes
- If the only signal is weekly status updates, output grows but quality drifts—teams optimize for activity because outcome feedback is delayed.
