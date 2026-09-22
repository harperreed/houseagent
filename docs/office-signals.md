# Office signals

The office agent publishes measured observations, Jev's interpretation, and
optional narrative as separate signals. A failed writer cannot erase an office
event. Silence is a valid narrative result, not proof that nothing happened.

## Configuration

Use `uv sync --locked` and Python 3.13 for local development. Containers use
Python 3.12. Put credentials in the ignored `.env` file:

```dotenv
TYPESAFE_API_KEY=your-typesafe-key
OPENAI_API_KEY=your-openai-key
TYPESAFE_DEFAULT_MODEL=jev-latest
NARRATIVE_MODEL=gpt-5.6-terra
VISION_MODEL=gpt-5.6-luna
SIGNAL_TOPIC=houseevents/office/signals
NOTIFICATION_TOPIC=houseevents/ai/publish
NARRATIVE_REVIEW_ENABLED=true
```

Jev decides significance and whether to narrate. With final review enabled, Jev
also approves each draft. The narrative model writes from evidence; the vision
model describes visible facts.
`CLASSIFIER_MODEL`, `SYNTHESIS_MODEL`, and the OpenAI speak/silence filter are
retired from the office pipeline. Use `NARRATIVE_MODEL` and `VISION_MODEL` for
explicit overrides instead of the former severity-based model selection.

Current OpenAI model roles were checked against the official
[Terra](https://developers.openai.com/api/docs/models/gpt-5.6-terra) and
[Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna) documentation.
The [TypeSafe SDK](https://docs.typesafe.ai/introduction/quickstart) supports
typed questions; its confidence describes its answer distribution, not sensor
accuracy. Pin `TYPESAFE_DEFAULT_MODEL` to a tested Jev version for repeatable
deployment behavior; `jev-latest` is a moving alias.

## Signal contract

`SIGNAL_TOPIC` carries JSON envelopes with these fields:

| Field | Meaning |
| --- | --- |
| `id`, `kind` | Unique signal ID and observation/activity/narrative/operational kind |
| `emitted_at`, `observed_at` | UTC publication and observation times |
| `location` | Site, floor, and zone |
| `evidence_ids` | Stable references to the contributing measured observations |
| `observations` | Evidence values and prior known values, carried by observation signals |
| `judgment` | Jev category, significance, narration decision, confidence, and model |
| `parent_signal_id` | The activity signal a narrative describes |
| `text` | Published narrative text, when present |
| `error_code` | Operational failure category, without raw provider errors |

Consumers should branch on `kind`, not parse prose. Activity is an inferred
interpretation; observation is the measured evidence. Unknown initial state is
not an arrival. Images are omitted from the evidence sent for judgment. The
camera handler fetches snapshots through Home Assistant and sends them directly
to the vision API. Camera MQTT events carry analysis and capture metadata only;
they contain no image bytes, image URLs, or local snapshot paths.

The existing `NOTIFICATION_TOPIC` continues carrying published plain text for
speech and other existing consumers. The dashboard subscribes to both topics.

## Timing and failure behavior

- `SITUATION_WINDOW_SECONDS=60`: maximum event-time span per location group.
- `OBSERVATION_FRESHNESS_SECONDS=300`: stale data expires; future and out-of-order
  readings do not replace newer state. Unknown zones do not corroborate across
  different sensors.
- `NARRATIVE_COOLDOWN_SECONDS=1200`: minimum spacing between optional narratives.
- `NARRATIVE_REVIEW_ENABLED=true`: Jev reviews each draft before publication.
  Set to `false` to skip only that final review. Jev still assesses the event
  and decides whether to narrate; draft generation, delivery acknowledgment,
  and cooldown still apply. Only `true` and `false` are accepted.
- Recent judgment and narrative context is bounded. State and cooldown are
  process-local; a restart loses them. This release is not a durable event store.

Measured evidence publishes before Jev assessment. Judgment failure produces an
operational signal and suppresses optional commentary. Writer or review failure
leaves the observation and activity signals intact. MQTT callbacks enqueue work
onto a bounded worker; overflow is reported rather than silently hidden.
Signals and narrative text use QoS 1 with a five-second broker acknowledgment
limit. Observation state commits only after acknowledgment, so a failed window
can be replayed while independent windows continue. Cooldown starts after
confirmed text delivery.

MQTT delivery is not exactly once: an acknowledgment can be lost after delivery.
Consumers should deduplicate measured facts using `evidence_ids`. Failed judgment
or narrative stages are reported but are not durably retried.

Legacy timestamps without an offset are interpreted in the process's local
timezone and normalized to UTC; generated timestamps include a UTC offset.
Producers should send ISO 8601 timestamps with an explicit offset. Jev confidence must not
be presented as proof that the inferred physical event occurred.

## Verification

Run `scripts/check` for pinned Ruff, type checking of the signal/worker modules,
and the entire pytest suite. Transport tests exercise actual SDKs against local
HTTP fixtures; they do not measure live model quality.

Use `scripts/check-live --help` for the isolated real broker/API scenario. It
must not publish to office production topics. Narrative acceptance is
probabilistic: a valid decision to remain silent is not a test failure.

Use `scripts/replay-logs --log <agent.log> --start 0 --limit 40` to replay a
bounded range of captured Docker `house-agent` batches with their recorded
receipt clocks. The command loads model credentials from `.env`, starts a
temporary loopback Mosquitto broker, overrides output topics with random
`validation/` topics, and writes detailed JSON under `.scratch` by default. It
never connects to the configured production MQTT broker.
