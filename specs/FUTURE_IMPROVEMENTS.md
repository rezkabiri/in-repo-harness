# Future Improvements & Deferred Ideas (Post-v1)

Items intentionally deferred during design brainstorming to keep v1 lightweight, portable, and low-friction for FDE teams. Each item can be revisited in a future version once the core workflow is proven.

---

## 1. Living Requirement State (`#1`)
- **JSON-first source of truth with automated multi-branch reconciliation (Variant 1B):** Using `pm/graph.json` as the primary write target (like `VERSIONS.json`) and rendering Markdown from it, enabling automated `reconcile` on multi-branch requirement conflicts. *(v1 uses Structured Markdown as source of truth → compiled `pm/graph.json`.)*

## 2. Pre-Build Framing (`#2`)
- **Persistent Build Briefs (`docs/briefs/`):** Saving Build Briefs as committed repo artifacts for complex features or compliance trails. *(v1 keeps Build Briefs ephemeral in chat / PR descriptions.)*

## 3. Edge-Case Registry & Regression Memory (`#3`)
- **Hard CI gate on `UNVERIFIED` edge cases:** Failing CI if an `Active` / `Implemented` edge case lacks a concrete test, fixture, or eval anchor. *(v1 allows temporary `UNVERIFIED` status with warnings.)*
- **Client-specific vs. global namespaces & workaround expiry dates:** First-class metadata for temporary per-client workarounds with automatic staleness/expiration alerts.

## 4. Ask → Code → Verification Drift Audit (`#4`)
- **Fine-grained file/symbol-level `Implemented-In:` anchors:** Tracking exact file paths or function symbols on every `REQ`/`EC` instead of component-level links (`COMP:<name>`). *(v1 uses component-level links to avoid link rot during refactors.)*
- **Broad Reverse Drift ("Shadow Behavior") scanning:** Full-codebase scanning for undocumented logic. *(v1 keeps this tightly scoped to high-signal surfaces like prompts/schemas, or skips it where it adds clutter.)*

## 5. Eval Tracking Over Time (`#5`)
- **Exploratory / `dirty` run logging:** Allowing unmapped or dirty working-tree runs in the eval ledger. *(v1 keeps `EVAL_LOG.jsonl` strictly for clean, `semver`-mapped milestone/PR runs to avoid noise.)*
- **Configurable metric regression thresholds:** Defining per-metric tolerance bounds in config (e.g., max latency increase or min accuracy floor) to trigger automated regression alerts or CI gates. *(v1 flags deltas in the diff/summary and leaves the tradeoff decision to the FDE.)*

---

## 6. Runtime LLM Pipeline Modules (Post-v1 Add-Ons)
Deferred from `DEV_WORKFLOW_SPEC.md` Part II so v1 remains 100% Python 3.9+ stdlib, SDK-agnostic, and portable across any industry:
- **`rules-engine`:** Single-source YAML business/behavior rules rendered via `{{rule:<id>}}` into agent prompts and evaluator rubrics, with bidirectional CI traceability and auto-generated docs tables.
- **`prompt-capture`:** Offline HTTP transport-layer recorder/replayer with SHA-256 request baselines (`baseline_requests.json`) and golden outputs (provides objective `patch` proof for `semver` without live API calls).
- **`prompt-surface`:** Static prompt and response-schema extraction per runtime context with visible placeholders (`⟪document⟫`), SHA-256 digests, and cross-context diffing.
- **`api-resilience`:** Thread-safe AIMD adaptive concurrency limiter (HTTP `429` multiplicative decrease with cooldown / HTTP `200` additive increase) + per-call/scoped HTTP and token telemetry (`Tally`).

