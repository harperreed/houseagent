# Office narration calibration — 2026-09-19

Doctor Biz requested calibration against the live HouseAgent and chose occasional
highlights: a few useful or funny lines per hour. Production was read-only.

## Source and input recovery

Captured the bounded last 72 hours of Docker logs from `house-agent` and
`sensor-collector` on `192.168.23.123` (`officetools`). The agent capture contains
978 batches and 4,724 events from September 16 22:39 UTC through September 19
19:01 UTC (68.36 hours). It records 796 narratives after the first captured input,
about 81% of batches and 11.6 per hour over the whole span.

The rewrite initially normalized only 105 events. Another 4,556 carry Home
Assistant attributes as a string containing enum-keyed Python representations.
Those strings now remain inert `attributes.source_text`; they are never evaluated.
Literal `"None"` areas normalize to unknown, keeping unrelated sensors separate.
After that fix, 4,661 events normalize (98.7%). The other 63 are `media_change`
messages outside the supported sensor contract. They still produce an explicit
invalid-input signal; this calibration does not silently drop them.

Raw logs, individual model requests, and detailed results remain in ignored
`.scratch/calibration/`. Only sanitized fixtures enter Git.

## Method and results

The real normalizer and state reducer processed all events in receipt-time order,
using recorded clocks rather than pretending old readings were current. Jev and
Terra calls used real APIs. Sampled windows cover motion, speech, door contacts,
locks, sensor availability, presence trackers, and other recorded signals.

A September 17 development sample contained 24 windows. The first candidate
stayed silent on a September 18 validation sample, so it was rejected. Its
criteria still treated narration mainly as an alert rather than occasional office
commentary. September 18 therefore became development evidence, not a claimed
untouched test set.

After freezing the revised criteria, a separate September 19 sample contained
18 previously unused windows:

| Check | Existing Jev policy | Calibrated candidate |
| --- | ---: | ---: |
| Windows eligible for drafting | 0 | 11 |
| Drafts accepted by Jev | 0 | 3 |
| Invented identity, motive, count, or danger accepted | — | 0 of 4 |
| Repeated joke accepted | — | 0 of 1 |

These stratified samples test behavior across event types; they do not estimate
hourly output frequency or establish statistical model accuracy. They use sampled
judgment histories and common candidate drafts, without the runtime cooldown. The actual
pipeline also applies cooldown, so eligible drafts are not publication counts.

A six-window writer comparison produced four Jev-accepted Terra drafts and two
Astra drafts. That small comparison does not establish general model superiority;
it gave no reason to change the existing Terra default.

Two accepted held-out examples:

> The Front Door unlocked, then locked five seconds later, like it remembered the meeting was virtual.

> Speaking was detected on and off; the room appears to be trying Morse code.

The door timestamps differ by 5.28 seconds. The speech window contains four
on/off readings. The comparisons are nonliteral jokes, not claims about a meeting
or actual Morse code.

## Selected policy

- Jev classifies the measured event, independently of whether it is worth saying.
- Ordinary, supported activity can be narration material; unknown baselines,
  broken values, and personal home trackers do not establish office arrivals.
- Narration eligibility: 0.6. Subjective draft value: 0.6.
- Factual grounding remains 0.8; maximum repetition score remains 0.2.
- Default narrative cooldown: 1,200 seconds, roughly three opportunities per hour.
- Terra writes one concise grounded line; Jev still decides whether it is emitted.
- Prompts avoid treating legacy zone codes as physical room names and avoid
  generic insults or jokes about sensor paperwork.

TypeSafe's [Noul documentation](https://docs.typesafe.ai/primitives/noul) defines
an answer as the probability of “yes” and supports explicit true/false criteria.
These thresholds are empirical policy choices, not sensor-accuracy percentages.

## End-to-end verification

The chronological candidate replay used the actual listener, real Jev/Terra
requests, and a disposable loopback Mosquitto broker. It replayed 60 consecutive
batches from September 17, preserving 84.20 minutes of recorded receipt time.
The candidate policy and writer were injected into the listener for this trial;
the final CLI run against production classes is recorded separately below.

- 153 observation signals, 149 activity signals, four narrative signals.
- Four spoken lines in 84.20 recorded minutes (2.85 per hour in this short sample).
- All narrative gaps exceeded the configured 20 minutes.
- Three operational signals corresponded to known unsupported music-change
  events. No judgment, writer, review, or MQTT failure occurred.
- All five negative controls also passed against the implemented production
  `JevJudge`, without the experimental tracing policy.

The production classes then replayed the same 60 batches with real providers and
broker: 153 observation, 149 activity, two narrative, and three known invalid-input
signals. There were no provider or transport failures. The two lines were 22.81
recorded minutes apart (1.43 lines/hour over this short replay). Variation from the
candidate trial is expected from stochastic generation and judgment.

Command: `scripts/replay-logs --log .scratch/calibration/agent.log --start 7 --limit 60 --output .scratch/calibration/production-replay.json`.
That run began before a CLI reporting fix: its saved `source.log` mistakenly names
the output path, and it lacks the explicit writer-model field. Its batch indices,
receipt times, signals, and traces remain valid. A final one-batch real API/broker
smoke run verified the corrected source path, selected counts, Terra model name,
and 1,200-second cooldown. Unit tests cover parse failures and overwrite protection.

The canonical `scripts/check` passed all 220 tests, Ruff, and the project's typed
modules. Targeted mypy also passed for the replay CLI. Input normalization and
calibration policy changes each had failing tests before implementation.

This is one morning's replay, not a guaranteed future rate or a broad humor-quality
benchmark. State remains process-local and resets on restart. No production
service, topic, configuration, or container was changed.

Independent final review passed specification and quality checks, including a fresh
63-test focused run and verification of narrative parent/evidence links.
