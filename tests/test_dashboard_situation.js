// ABOUTME: Checks the live dashboard keeps confidence visible in situation summaries.
// ABOUTME: Runs the actual browser script against a small DOM surface with Node's test runner.

const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function element() {
    return {
        children: [],
        textContent: '',
        appendChild(child) { this.children.push(child); },
        prepend(child) { this.children.unshift(child); },
        append(child) { this.children.push(child); },
        addEventListener() {},
        get lastElementChild() { return this.children.at(-1); }
    };
}

test('situation summary shows confidence', () => {
    const elements = new Map();
    const document = {
        getElementById(id) {
            if (!elements.has(id)) elements.set(id, element());
            return elements.get(id);
        },
        createElement: element
    };
    document.getElementById('configured-cameras').textContent = '[]';
    const context = vm.createContext({document, EventSource: class {}, console});
    vm.runInContext(fs.readFileSync('web/static/dashboard.js', 'utf8'), context);
    vm.runInContext(`addMessage({type: 'situation', timestamp: '2026-09-22T12:00:00Z',
        payload: {messages: [{zone_id: 'entry', sensor_type: 'motion'}], confidence: 0.84}})`, context);

    const summary = document.getElementById('situations').children[0].children[1].textContent;
    assert.match(summary, /Confidence: 84%/);
});
