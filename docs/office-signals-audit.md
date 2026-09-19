# Office signal audit — 2026-09-19

Doctor Biz's goal: emit useful signals about office activity. Narrative is one
signal. Jev owns judgment; the text model writes prose. Prefer small changes.

This is an audit and proposed direction, not an approved implementation spec.

## Findings

| Priority | Evidence | Consequence |
| --- | --- | --- |
| High | `agent_listener.py:119-150` gates and publishes prose without a structured signal envelope. | Downstream consumers cannot reliably distinguish observations, judgments, and narrative. |
| High | `house_bot.py:61-104` asks OpenAI whether to respond, supplies only the current batch, and defaults to true on errors. | Repetition judgments lack prior context; filter failure increases noise. |
| High | `situation_builder.py:41-86` treats any two distinct sensor IDs as corroboration, assigns 0.8 confidence, and does not use timestamps or the floor plan. | Unrelated events become an apparently confident situation. |
| High | `agent.py:on_message` synchronously invokes the listener; the listener performs embeddings, search, judgment, and synthesis before returning. | Remote latency blocks MQTT callback processing. |
| High | `web/templates/dashboard.html:createSituationElement/createSensorElement/addToAllEvents` inserts zones, sensor types, IDs, and topics into HTML without escaping. | Untrusted MQTT fields can become browser markup. Fix before wider exposure; deployment access controls were not audited. |
| Medium | `house_bot.py:125-147` awards confidence points only above 0.8, while the builder always emits 0.8. Remaining points total at most 0.6; synthesis requires above 0.7. | Normal builder output cannot reach the high-severity branch. |
| Medium | `agent_listener.py:75,128-134` stores the current situation before selecting the previous one; fallback batches retain an older situation. | The previous-state argument is wrong. Normal nonempty history currently masks its effect because synthesis ignores that argument when history exists. |
| Medium | `house_bot.py:199-200` accepts tool requests only from dictionaries; the listener supplies a JSON string. No model tool-call loop exists. | Advertising tools in the prompt does not make them callable on the normal listener path. The separate camera request handler does work independently. |
| Medium | `agent_listener.py:84-102` embeds and stores current content before searching for context. | Search can retrieve the current batch itself; even suppressed batches incur embedding work. |
| Medium | `prompts/housebot_system.txt` forbids helpfulness and demands mockery every time. | The prompt rewards repetitive contempt over useful observation. |
| Medium | `tests/test_camera_integration.py:test_end_to_end_camera_flow` mocks camera execution, file reads, and MQTT. | The named end-to-end test does not establish live camera-to-broker behavior. |

## Recommended direction

Keep Python, MQTT, sensor conversion, and camera capture. Avoid a rewrite.

1. Normalize observations and retain latest sensor state with observation times.
   Derive changes in code; partition candidate situations by site, floor, zone,
   and a bounded time window. Carry evidence references and freshness.
2. Give Jev current evidence, changes, and recently emitted signals. Ask separate
   bounded questions about event category, significance, and whether narration
   is warranted. Include an unknown outcome. Code applies cooldown and duplicate
   rules; do not confuse model confidence with sensor reliability.
3. Publish validated structured signals independently of prose. Proposed fields:
   ID, kind, observation time, location, evidence references, judgment and its
   uncertainty. Explicitly distinguish sensor observations from inferred activity.
4. Only when narration is warranted, give the writer selected facts and recent
   narrative history. Jev judges grounding, repetition, and comic quality of a
   bounded set of drafts, including an option to say nothing. No unlimited retries.
   Narrative links back to its underlying signal.
5. A Jev failure emits an operational failure signal and suppresses optional
   commentary; it must not be interpreted as evidence that the office is quiet.
   A writer failure must not discard the underlying office signal.

Use TypeSafe's documented Python SDK for the in-process integration. The sibling
`../judgement` CLI is a useful existing integration reference, but adds a Go binary
and subprocess boundary if adopted here. Current docs support typed Choice,
Score, and Noul questions against a shared state:
<https://docs.typesafe.ai/introduction/quickstart>.
Confidence describes the answer distribution, not verified physical truth:
<https://docs.typesafe.ai/confidence>.

Humor direction: specific, brief, dry observations; occasional absurdity; no
invented people, motives, or events. A quiet office is allowed to remain quiet.
Illustrative narrative for repeated measured door openings: “The front door has
opened six times in ten minutes. Strong quarter for hinges.”

## Alternatives and first scope

- Prompt changes plus swapping the speak/silence filter to Jev: smallest patch,
  but retains prose as the product and weak situation construction.
- Structured signals plus Jev judgment: recommended. Establish the core contract
  and truthful evidence before expanding personality or tool use.
- New agent framework or rewrite: larger change with no demonstrated need.

Agree the signal contract before implementation. First delivery should prove
structured signal emission survives writer failure, silence survives repetitive
input, unrelated zones do not corroborate each other, and judgment outages are
observable. Add regression tests before fixes. Use real broker/API checks for
end-to-end evidence, and a small labeled event replay for judgment and humor
quality. Existing mock-based tests cannot establish either.

## Verification

- Clean tracked working tree at audit start; baseline commit `c463d3c`.
- `uv run pytest -q` could not install locked ONNX Runtime under Python 3.14.
- `uv run --python 3.13 --locked pytest -q`: **138 passed**, 3.96 seconds.
- No application changes, deployment, live office replay, or live Jev request.
- No configured type checker or standalone canonical check script found.
  Ruff is configured through pre-commit; a repository-wide lint audit was not run.
- Findings were checked against source; production frequency and impact remain
  unmeasured. Fix the signal/judgment boundary before calling the redesign ready,
  and fix unsafe dashboard rendering before wider deployment.
