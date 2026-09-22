# HouseAgent Web Dashboard

Real-time monitoring interface for HouseAgent with live MQTT message streaming.

Camera events carry analysis and metadata only. Photos are not sent over MQTT;
see [camera analysis](docs/ha-camera-analysis.md).

## Features

- **Real-time Updates**: Server-Sent Events (SSE) for instant message streaming
- **Judgments table**: Jev category, significance, confidence, narrate/inspect decisions, and model
- **Camera analysis table**: Capture time, camera, location, and full vision response
- **GlaDOS Responses**: See AI-generated responses as they happen
- **Situation Detection**: Monitor clustered events and correlated sensor data
- **Sensor Events**: Live feed of all sensor activity
- **System Log**: Recent event history retained in memory

## Running the Dashboard

### Local Development

```bash
uv run web_dashboard.py
```

Access at: http://localhost:18675

### Docker Compose

```bash
docker-compose up dashboard
```

Access at: http://localhost:18675

## Dashboard Panels

**Judgments**
- Newest activity judgments first, with location and decision flags
- Narrate means eligible for drafting, not proof that a notification was delivered

**Camera Analysis**
- Newest responses first, including camera, capture time, location, and analysis
- Works with metadata-only events; no image is required
- Manual per-camera capture and capture-all controls remain available
- Opening or reconnecting the page never triggers a capture

**GlaDOS Responses** (Magenta)
- AI-generated witty responses
- Updates when agent publishes to NOTIFICATION_TOPIC

**Situations Detected** (Cyan)
- Clustered sensor events
- Shows zones, sensor types, and confidence scores
- Updates from MESSAGE_BUNDLE_TOPIC

**Recent Sensor Events** (Yellow)
- Individual sensor messages
- Home Assistant entity updates
- Office hierarchical sensor data

**All Events** (Green)
- Recent system log
- Raw MQTT message payloads
- Debugging and monitoring

The server retains its latest 100 events in memory, shared by all event types.
Tables show the relevant retained events on connection and update live. Restarting
the dashboard clears this history; reconnecting resumes retained updates without
the old 100-event stream cutoff. This is a monitor, not a permanent event archive.

## Configuration

The dashboard automatically uses your `.env` configuration:
- `MQTT_BROKER_ADDRESS` - MQTT broker host
- `MQTT_PORT` - MQTT broker port
- `MQTT_USERNAME` / `MQTT_PASSWORD` - Authentication (optional)
- `SUBSCRIBE_TOPIC` - Legacy sensor topic
- `NOTIFICATION_TOPIC` - AI response topic
- `MESSAGE_BUNDLE_TOPIC` - Situation bundles topic
- `FLOOR_PLAN_PATH` - Floor plan JSON for camera configuration

**MQTT Client ID:** Each dashboard instance uses a unique UUID-based client ID (`dashboard-{8-char-hex}`) to prevent broker connection conflicts when running multiple instances.

## Theme

Classic terminal aesthetic with color-coded message types:
- 🟣 Magenta = AI Responses (GlaDOS)
- 🔵 Cyan = Situations (Event clusters)
- 🟡 Yellow = Sensors (Raw data)
- 🟢 Green = System messages

Matrix-style green-on-black with retro CRT vibes.
