---
paths:
  - "docs/adr/**"
---

# ADRs

ADRs use Matt Pocock's format (`mattpocock/skills`, `skills/engineering/domain-modeling/ADR-FORMAT.md`).

- Write one only for an architectural decision (system shape, integration patterns, technology choices with lock-in, boundaries, deliberate deviations from the obvious design) that is hard to reverse, surprising without context, and the result of a real trade-off. Settings, guardrails and process belong in commit bodies.
- File: `docs/adr/NNNN-slug.md`, numbered one above the highest existing file. A title plus 1-3 sentences: context, decision, why. Add Status frontmatter, Considered Options or Consequences only when they add something.
- To reverse a decision, write a new ADR and set the old one's Status frontmatter to `superseded by ADR-NNNN`.
- ADRs record decisions only: no TODOs, tech debt or follow-ups.
