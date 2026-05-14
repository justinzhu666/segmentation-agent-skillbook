# Feature skills — capability index

Maps **user-visible scenarios** to feature skill docs. For tool-level contracts, use `core-skills/*/SKILL.md` and `tool-invocation-rules.md`.

| Scenario | Document |
|----------|----------|
| Natural language → persisted segment (full chain) | [feature-create-segment/SKILL.md](feature-create-segment/SKILL.md) |
| Multi-turn edits, UI definition round-trip, “similar to last” | [feature-multi-round-edit/SKILL.md](feature-multi-round-edit/SKILL.md) |
| Test/control split and persist | [feature-test-control/SKILL.md](feature-test-control/SKILL.md) |
| Cold start: recommend N starter segments | [feature-new-segment-recommendation/SKILL.md](feature-new-segment-recommendation/SKILL.md) |
| Enrichment suggestions when a draft already exists | [feature-enrichment-segment-recommendation/SKILL.md](feature-enrichment-segment-recommendation/SKILL.md) |
| No datasource named — guide cleanroom choice | [feature-cleanroom-guided/SKILL.md](feature-cleanroom-guided/SKILL.md) |
| Two credible SQL interpretations — user picks A/B | [feature-dual-options/SKILL.md](feature-dual-options/SKILL.md) |
| Dataset combination / mixed-source violations | [feature-dataset-combination/SKILL.md](feature-dataset-combination/SKILL.md) |
| Large tool payloads and `ResourceMiddleware` | [feature-large-tool-response/SKILL.md](feature-large-tool-response/SKILL.md) |

## Merged capabilities (no standalone feature SKILL)

| Topic | Where it lives |
|-------|----------------|
| Multi-dataset / INTERSECT-style composition | [shared/ddl-and-tree-conventions.md](../shared/ddl-and-tree-conventions.md), [feature-create-segment/SKILL.md](feature-create-segment/SKILL.md), generator prompts |
| Revert / history-style undo | [feature-multi-round-edit/SKILL.md](feature-multi-round-edit/SKILL.md) (message + resource semantics) |
