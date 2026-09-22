# Deployment Guide

## Prerequisites

- Docker and Docker Compose
- MQTT broker accessible from container
- OpenAI API key
- TypeSafe API key for Jev judgments
- Floor plan JSON configured

## Configuration

1. Copy example config:
```bash
cp .env.example .env
```

2. Edit `.env` with your settings:
   - MQTT broker address
   - OpenAI API key
   - TypeSafe API key and the settings in [Office signals](office-signals.md)
   - Floor plan path
   - `HOME_ASSISTANT_URL` and `HOME_ASSISTANT_TOKEN` for camera snapshots
   - Camera `ha_entity_id` mappings in the existing floor plan

3. Create floor plan config at `config/floor_plan.json`

4. Run `scripts/check` and `scripts/check-live` before deployment. The live check
   starts a disposable local broker and uses validation topics. It does not
   publish on your office broker.

The agent image includes prompts and the default floor plan. Compose's existing
mounts can override them. Set `SIGNAL_TOPIC` for structured events and keep
`NOTIFICATION_TOPIC` for plain-text speech consumers. Restarting loses in-memory
sensor state and narrative cooldown; this version is not a durable event store.

## Docker Deployment

```bash
# Build image
docker-compose build

# Start services
docker-compose up -d

# View logs
docker-compose logs -f house-agent

# Stop services
docker-compose down
```

## Monitoring

The agent logs connection events through structlog (`mqtt.connected`,
`mqtt.disconnected`, and `mqtt.unexpected_disconnect`). Monitor `SIGNAL_TOPIC`
for observation, activity, narrative, and operational envelopes.

Operational `error_code` values include `invalid_input`, `judgment_failed`,
`narrative_failed`, `review_failed`, `queue_full`, and `publish_failed`. If the
broker itself is unavailable, the agent logs `operational_signal.publish_failed`
because it cannot deliver that failure signal either.

## Troubleshooting

### No messages received
- Check MQTT broker connectivity
- Verify topic subscriptions match sensor topics
- Check `SUBSCRIBE_TOPIC` and office topic pattern

### Validation errors
- Check sensor message format matches schema
- Review `message.validation_failed` logs
- Verify zone mappings in config

### Tools not executing
- Ensure `ENABLE_TOOLS=true`
- Check floor plan JSON is valid
- Review tool budget settings
