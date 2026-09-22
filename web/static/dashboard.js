// ABOUTME: Renders the dashboard from one live event stream and keeps recent rows bounded.
// ABOUTME: Shows camera analysis as metadata while leaving captures under manual controls.

const aiMessages = document.getElementById('ai-messages');
const situations = document.getElementById('situations');
const sensorEvents = document.getElementById('sensor-events');
const allEvents = document.getElementById('all-events');
const judgmentRows = document.getElementById('judgment-rows');
const cameraAnalysisRows = document.getElementById('camera-analysis-rows');
const statusIndicator = document.getElementById('status-indicator');
const statusText = document.getElementById('status-text');
const messageCount = document.getElementById('message-count');
const cameraGrid = document.getElementById('camera-grid');
const refreshAllButton = document.getElementById('refresh-all-btn');
const configuredCameras = JSON.parse(document.getElementById('configured-cameras').textContent);
const seenIds = new Set();
const seenOrder = [];
const ROW_LIMIT = 100;
let totalMessages = 0;

function display(value) {
    return value === undefined || value === null || value === '' ? '—' : String(value);
}

function timeLabel(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
}

function locationLabel(site, floor, zone) {
    return [site, floor === undefined || floor === null ? null : `Floor ${floor}`, zone]
        .filter(value => value !== undefined && value !== null && value !== '')
        .join(' / ') || '—';
}

function cell(row, value, className) {
    const td = document.createElement('td');
    td.textContent = display(value);
    if (className) td.className = className;
    row.appendChild(td);
}

function insertTableRow(body, row, timestamp) {
    body.querySelector('.empty-row')?.remove();
    const sortTime = new Date(timestamp).getTime();
    row.dataset.sortTime = Number.isNaN(sortTime) ? '0' : String(sortTime);
    const following = Array.from(body.rows).find(existing =>
        Number(existing.dataset.sortTime) < Number(row.dataset.sortTime));
    body.insertBefore(row, following || null);
    while (body.rows.length > ROW_LIMIT) body.lastElementChild.remove();
}

function addJudgment(data) {
    const payload = data.payload;
    if (!payload || payload.kind !== 'activity' || !payload.judgment) return;
    const judgment = payload.judgment;
    const location = payload.location || {};
    const timestamp = payload.observed_at || payload.emitted_at || data.timestamp;
    const row = document.createElement('tr');
    cell(row, timeLabel(timestamp), 'time-cell');
    cell(row, locationLabel(location.site_id, location.floor, location.zone_id));
    cell(row, judgment.category);
    cell(row, judgment.significance);
    cell(row, typeof judgment.confidence === 'number'
        ? `${Math.round(judgment.confidence * 100)}%` : '—', 'number-cell');
    cell(row, judgment.narrate === true ? 'Yes' : judgment.narrate === false ? 'No' : '—');
    cell(row, judgment.inspect === true ? 'Yes' : judgment.inspect === false ? 'No' : '—');
    cell(row, judgment.model);
    insertTableRow(judgmentRows, row, timestamp);
}

function addCameraAnalysis(data) {
    const payload = data.payload;
    const attrs = payload && payload.attributes;
    if (!attrs || !attrs.vision_analysis) return;
    const timestamp = attrs.timestamp || payload.timestamp || data.timestamp;
    const cameraId = String(payload.entity_id || '').replace(/^camera\./, '');
    const row = document.createElement('tr');
    cell(row, timeLabel(timestamp), 'time-cell');
    cell(row, attrs.camera_name || cameraId);
    cell(row, locationLabel(payload.site_id, payload.floor, attrs.zone || payload.zone_id || payload.area));
    cell(row, attrs.vision_analysis, 'analysis-cell');
    insertTableRow(cameraAnalysisRows, row, timestamp);
}

function messageElement(timestamp, content, type, topic) {
    const item = document.createElement('div');
    item.className = `message ${type}`;
    const time = document.createElement('div');
    time.className = 'message-time';
    time.textContent = timeLabel(timestamp);
    item.appendChild(time);
    if (topic) {
        const topicElement = document.createElement('div');
        topicElement.className = 'message-topic';
        topicElement.textContent = topic;
        item.appendChild(topicElement);
    }
    const body = document.createElement('div');
    body.className = 'message-content';
    body.textContent = display(content);
    item.appendChild(body);
    return item;
}

function prependMessage(container, element) {
    container.prepend(element);
    while (container.children.length > 20) container.lastElementChild.remove();
}

function addMessage(data) {
    if (data.type === 'camera') return;
    if (data.type === 'ai_response') {
        prependMessage(aiMessages, messageElement(data.timestamp, data.payload, 'ai'));
    } else if (data.type === 'office_signal') {
        prependMessage(situations, messageElement(data.timestamp,
            JSON.stringify(data.payload), 'situation'));
    } else if (data.type === 'situation') {
        const payload = typeof data.payload === 'string' ? JSON.parse(data.payload) : data.payload;
        const messages = payload.messages || [];
        const zones = [...new Set(messages.map(message => message.zone_id).filter(Boolean))];
        const types = [...new Set(messages.map(message => message.sensor_type).filter(Boolean))];
        let summary = `${messages.length} events in ${zones.join(', ') || 'unknown zone'}\nSensors: ${types.join(', ') || 'unknown'}`;
        if (payload.confidence) summary += `\nConfidence: ${(payload.confidence * 100).toFixed(0)}%`;
        prependMessage(situations, messageElement(data.timestamp, summary, 'situation'));
    } else {
        const payload = data.payload;
        const content = payload && typeof payload === 'object'
            ? `${display(payload.entity_id || payload.sensor_id || 'unknown')}: ${display(payload.to_state ?? payload.value ?? JSON.stringify(payload))}`
            : payload;
        prependMessage(sensorEvents, messageElement(data.timestamp, content, 'sensor', data.topic));
    }
}

function receiveEvent(data) {
    if (data.id !== undefined && data.id !== null) {
        const id = String(data.id);
        if (seenIds.has(id)) return;
        seenIds.add(id);
        seenOrder.push(id);
        if (seenOrder.length > ROW_LIMIT * 2) seenIds.delete(seenOrder.shift());
    }
    totalMessages++;
    messageCount.textContent = `${totalMessages} messages`;
    if (data.type === 'office_signal') addJudgment(data);
    if (data.type === 'camera') addCameraAnalysis(data);
    addMessage(data);
    prependMessage(allEvents, messageElement(data.timestamp,
        JSON.stringify(data.payload, null, 2), data.type, data.topic));
}

function renderCameraControls() {
    if (!configuredCameras.length) {
        const empty = document.createElement('p');
        empty.className = 'camera-empty';
        empty.textContent = 'No cameras configured.';
        cameraGrid.appendChild(empty);
    }
    configuredCameras.forEach(camera => {
        const card = document.createElement('div');
        card.className = 'camera-card';
        const name = document.createElement('span');
        name.className = 'camera-name';
        name.textContent = display(camera.name || camera.id);
        const zone = document.createElement('span');
        zone.className = 'camera-zone';
        zone.textContent = display(camera.zone);
        const button = document.createElement('button');
        button.className = 'capture-btn';
        button.type = 'button';
        button.textContent = 'Capture Now';
        button.dataset.cameraId = camera.id;
        button.dataset.zone = camera.zone || '';
        card.append(name, zone, button);
        cameraGrid.appendChild(card);
    });
}

renderCameraControls();
const eventSource = new EventSource('/stream');
eventSource.onopen = () => {
    statusIndicator.className = 'status-dot connected';
    statusText.textContent = 'Connected';
};
eventSource.onerror = () => {
    statusIndicator.className = 'status-dot error';
    statusText.textContent = 'Connection Error';
};
eventSource.onmessage = event => {
    try {
        receiveEvent(JSON.parse(event.data));
    } catch (error) {
        console.error('Invalid dashboard event:', error);
    }
};

refreshAllButton.addEventListener('click', () => {
    fetch('/api/camera/refresh_all', {method: 'POST'})
        .then(response => {
            if (!response.ok) throw new Error(`Camera refresh failed (${response.status})`);
            return response.json();
        })
        .then(result => {
            if (!result.success) throw new Error(result.error || 'Camera refresh failed');
            refreshAllButton.textContent = 'Refreshing...';
            setTimeout(() => { refreshAllButton.textContent = 'Refresh All'; }, 2000);
        })
        .catch(error => {
            console.error('Manual refresh failed:', error);
            refreshAllButton.textContent = 'Refresh failed';
            setTimeout(() => { refreshAllButton.textContent = 'Refresh All'; }, 5000);
        });
});

cameraGrid.addEventListener('click', event => {
    const button = event.target.closest('.capture-btn');
    if (!button) return;
    button.textContent = 'Capturing...';
    button.disabled = true;
    fetch('/api/camera/capture', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({camera_id: button.dataset.cameraId, zone: button.dataset.zone})
    })
        .then(response => {
            if (!response.ok) throw new Error(`Camera capture failed (${response.status})`);
            return response.json();
        })
        .then(result => {
            if (!result.success) throw new Error(result.error || 'Camera capture failed');
            setTimeout(() => {
                button.textContent = 'Capture Now';
                button.disabled = false;
            }, 5000);
        })
        .catch(error => {
            console.error('Capture failed:', error);
            button.textContent = 'Capture failed';
            setTimeout(() => {
                button.textContent = 'Capture Now';
                button.disabled = false;
            }, 5000);
        });
});
