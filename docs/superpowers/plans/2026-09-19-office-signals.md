# Office Signals Implementation Plan

> For agentic workers: use subagent-driven-development with TDD and task review.

**Goal:** Emit evidence-backed office signals, using Jev for judgment and a text
model only for optional narrative, within the existing Python/MQTT service.

**Architecture:** Normalize and partition observations, retain current state,
ask bounded Jev questions, publish structured signals before drafting narrative.
Run processing on one worker outside MQTT callbacks. Keep the existing text
notification topic as the narrative delivery contract.

**Tech Stack:** Python 3.13 locally (3.12 Docker), Pydantic, paho-mqtt,
typesafe-sdk 0.6, OpenAI, pytest.

## Global Constraints

- No alternate LLM decision path or fallback to speaking on judgment failure.
- Facts and inferred judgments stay distinguishable; no invented occupants.
- No rewrite, new agent framework, competing implementation, or worktree.
- Preserve MQTT input and text notification contracts; add SIGNAL_TOPIC.
- Source files use two ABOUTME comment lines; tests precede production changes.
- Unit and transport integration tests must exercise application logic. Live
  end-to-end tests use a real isolated broker and real API credentials.
- Credentials are never logged or committed; no live office-topic publishing.
- No hook bypass. Existing tests that assert retired decision behavior must be
  replaced by stronger tests of the new behavior, not silently dropped.

## Approved scope

Doctor Biz approved docs/office-signals-audit.md and implementation on 2026-09-19.
No further design approval needed. Structured signals are primary, narration is
optional. Defaults: 60-second grouping window, 5-minute observation freshness,
120-second narrative cooldown, bounded recent signal history of 20. Configure
these explicitly rather than hiding policy in prompts. State is process-local
for this first delivery; restarting loses narrative cooldown/history.

### Task 1: Evidence, signals, and Jev

Files: create `houseagent/signals.py`, `houseagent/office_state.py`,
`houseagent/judgment.py` and their unit/HTTP integration tests.

Interfaces:
- `OfficeState.observe(messages, now)` returns a list of `EvidenceWindow`.
- `EvidenceWindow` has `site_id`, `floor`, `zone_id`, `observed_at`, and
  observations carrying stable IDs, sensor identity/type, timestamp, current
  value, and previous value. Model serialization uses Pydantic JSON mode.
- `JevJudge.assess(window, recent_signals)` returns `Judgment` containing
  category, significance, narrate, confidence, model. Categories: activity,
  environment, equipment, unknown. Significance: routine, notable, urgent.
- `JevJudge.review(window, text, recent_narratives)` returns bool. It asks Jev
  separately about grounding, repetition, and whether this is worth saying.
- `OfficeSignal` is a validated envelope with id, kind (observation, activity,
  narrative, operational), emitted_at, observed_at, location, evidence IDs,
  optional judgment/text/parent signal ID/error code. No raw exceptions in output.

- [x] Write tests for separate sites/floors/zones, bounded event-time grouping,
  duplicate/old observations, timezone normalization, previous state, and stable
  evidence IDs. Unknown initial state is not an arrival. Empty input emits none.
- [x] Run tests and record expected failures before implementation.
- [x] Implement small models and state reducer with bounded/pruned state. Input
  uses existing SensorMessage normalization. Exclude image blobs from evidence.
- [x] Add real local HTTP server tests for actual SDK request/response handling,
  malformed results, missing answers, timeout, unknown/uncertain assessment,
  and draft rejection. Do not label this a live model end-to-end test.
- [x] Implement Jev adapter using verified SDK signatures, finite timeout and
  bounded retry. Missing key or bad answers raise a typed JudgmentError.
- [x] Run unit/transport tests, self-review, and hand off for task review.

### Task 2: Narrative and orchestration

Files: modify `houseagent/house_bot.py`, `houseagent/agent_listener.py`, `agent.py`,
existing relevant tests, prompts; create pipeline/worker tests as needed.

- [x] First test publication ordering, writer failure, Jev failure, duplicate
  suppression, cooldown, draft rejection, and recovery on the next batch.
- [x] Restrict HouseBot to drafting from evidence and recent narrative. Remove
  OpenAI speak/silence decisions and arbitrary severity model selection. Preserve
  the generate_response calling contract where useful; no second decision path.
- [x] Listener publishes observations and assessed activity before optional
  prose; narrative envelopes reference the activity signal. Publish approved
  prose to the existing notification topic. A failure emits an operational
  signal, never a fabricated quiet-office judgment.
- [x] Add a bounded FIFO worker in agent.py so callbacks enqueue promptly;
  report overflow, isolate batch failures, and drain/join on shutdown before
  disconnecting MQTT. Initialize resources in main() instead of import time.
- [x] Replace the forced-insult prompt with grounded dry humor and silence as
  an acceptable outcome. No fabricated names, motives, or diagnoses.
- [x] Run relevant regression tests and full suite; review task changes.

### Task 3: Delivery, validation, and review

Files: `.env.example`, `README.md`, deployment docs, `scripts/check`, live
scenario script/spec, dashboard rendering where signals enter existing UI.

- [x] Add tests for new signal subscription/rendering and escaped sensor fields
  before adjusting the dashboard. Preserve existing text and camera panels.
- [x] Document exact topics, payload examples, keys, failure policy, bounds,
  and migration from OpenAI decision configuration. Pin local Python 3.13.
- [x] Provide canonical check with lint, type checking for added typed modules,
  and full pytest. Do not sweep unrelated formatting through old files.
- [x] Add real broker/API scenario with temporary topics and no production
  publication. Verify signal ordering, JEV provenance, narrative linkage, and
  captured repeat suppression. Clearly report unavailable credentials.
- [x] Run canonical check, scenario if configured, fresh-eyes review and broad
  subagent review; fix substantive findings and rerun affected checks.
- [x] Commit and update this plan with results and remaining limitations.

## Progress

- Baseline: 138 tests pass on Python 3.13; no live credentials configured.
- Compaction count: 1.
- Task 1: complete; spec and quality review passed after three fixes.
- Foundations committed as `be1e9d8`; 186 tests, pinned Ruff, and mypy passed.
- Live Jev assessment returned `jev-1.13.0`; current OpenAI model IDs verified
  against official docs and the account model list.
- Live narrative-review regression: useful leak update now passes without
  requiring humor; unsupported accusation fails. Acceptance thresholds unchanged.
- Docker build/runtime resource smoke and real dashboard escaping checks passed.
- Task 2: delivery fixes pass 181 tests, Ruff, and mypy across eight modules.
  Broker acknowledgments precede state commits; independent windows survive
  failures; narrative cooldown starts after confirmed text delivery.
- Repeated live isolated-broker/API scenario and container build/runtime smoke
  passed after delivery fixes. Jev returned `jev-1.13.0`; live drafts were rejected,
  so accepted narrative delivery is covered locally but not observed live.
- Task 2 re-review passed. Whole-branch review found three input-boundary
  defects: generated legacy times beyond the batch cutoff, camera floor/site
  loss, and malformed timestamps escaping the collector callback. A single
  TDD fix wave also tightens final live-check failure and parent validation.
- Final review fix wave: six RED regressions reproduced all findings; 187
  tests, Ruff, and mypy passed after fixes. Strict live broker/API validation
  and rebuilt container runtime smoke passed. Final SPEC and QUALITY re-review
  passed with no remaining findings; the reviewer independently reran the six
  focused regressions. Fresh-eyes review complete.
- Delivery: commit on `feat/office-signals`; no production deployment.
- Known limits: process-local state/retries, possible duplicates after lost ACKs,
  and conservative live narration. Before office rollout, calibrate Jev and
  narrative style with recorded office events; accepted live narrative has not
  yet been observed. Physical camera capture was not tested against the office.
