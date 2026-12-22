import {api} from './api.js';
import {el, option} from './dom.js';
import {panel} from './report.js';

const policyFields = [
  ['timezone', 'Report timezone', 'Controls calendar dates, period boundaries and date-bounded rules.'],
  ['inactivity_grace', 'Inactivity grace', 'The longest idle gap that compatible observations may bridge.'],
  ['rounding', 'Rounding increment', 'Round each session to the nearest multiple. Sessions shorter than half of it count as zero.'],
];

const durationPattern = '[1-9][0-9]*[smhd]';
let inlinePolicy;

export function settings(state, edit) {
  inlinePolicy ??= policyControls(state.policy, edit.policySaved);
  inlinePolicy.update(state);
  return [inlinePolicy.panel];
}

function undoPolicy(previous, current) {
  return {kind: 'settings', heading: 'Undo policy change', intro: 'Restore the previous accounting policy.',
    build: () => ({policy: previous, expected: current}), success: 'Accounting policy restored.'};
}

function policyControls(initial, policySaved) {
  let saved = initial;
  let reported;
  let saving = false;
  let refreshing;
  const dirty = new Set();
  const pending = new Map();
  const errors = new Map();
  const status = el('p', {class: 'panel-note', role: 'status'});
  const zones = [...new Set(['UTC', initial.timezone, ...(Intl.supportedValuesOf?.('timeZone') ?? [])])];
  const timezones = el('datalist', {id: 'iana-timezones'}, zones.map(zone => option(zone)));
  const inputs = new Map();
  const fields = policyFields.map(([key, title, explanation]) => {
    const attrs = key === 'timezone' ? {list: timezones.id, placeholder: 'Europe/Berlin'} : {
      pattern: key === 'rounding' ? `0m|${durationPattern}` : durationPattern,
      title: key === 'rounding' ? 'Use 0m (off) or a positive duration such as 15m.' : 'Enter a positive duration such as 10m.',
    };
    const hint = `policy-help-${key}`;
    const input = el('input', {id: `policy-${key}`, value: initial[key], required: true, spellcheck: 'false',
      style: 'width: 100%', 'aria-describedby': hint, ...attrs,
      oninput: () => { dirty.add(key); setError(key); }, onblur: () => commit(key), onkeydown: event => {
        if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); commit(key); }
      }});
    inputs.set(key, input);
    return el('div', null, el('dt', null, el('label', {for: input.id}, title)), el('dd', null, input),
      el('dd', {id: hint, class: 'record-meta'}, explanation, key === 'rounding' ? ' Use 0m to turn rounding off.' : null));
  });

  function showStatus() {
    const text = errors.values().next().value ?? (saving ? 'Saving accounting policy…' : 'Changes save automatically.');
    if (status.textContent !== text) status.textContent = text;
  }

  function setError(key, message) {
    if (message) errors.set(key, message);
    else errors.delete(key);
    const input = inputs.get(key);
    if (message) input.setAttribute('aria-invalid', 'true');
    else input.removeAttribute('aria-invalid');
    showStatus();
  }

  function adopt(policy) {
    saved = policy;
    for (const [key, input] of inputs) {
      if (!dirty.has(key) && input.value !== saved[key]) input.value = saved[key];
    }
  }

  function commit(key) {
    const input = inputs.get(key);
    const value = input.value.trim();
    if (input.value !== value) input.value = value;
    if (!input.validity.valid) {
      pending.delete(key);
      setError(key, input.title || input.validationMessage);
      return;
    }
    dirty.add(key);
    pending.set(key, value);
    save();
  }

  async function save() {
    if (saving) return;
    saving = true;
    const previous = saved;
    while (pending.size) {
      const [key, value] = pending.entries().next().value;
      pending.delete(key);
      setError(key);
      if (value !== saved[key]) {
        try {
          saved = await api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({policy: {...saved, [key]: value}, expected: saved})});
        } catch (problem) {
          if (inputs.get(key).value === value) setError(key, problem.message);
          continue;
        }
      }
      if (inputs.get(key).value === saved[key] && !pending.has(key)) dirty.delete(key);
    }
    saving = false;
    showStatus();
    if (saved !== previous) {
      const refresh = policySaved(undoPolicy(previous, saved));
      refreshing = refresh;
      const result = await refresh;
      if (refreshing === refresh) {
        refreshing = undefined;
        if (result && !saving) adopt(result.policy);
      }
    }
  }

  showStatus();
  return {
    panel: panel('Accounting policy', 'Change a value and leave the field or press Enter to save it.',
      el('dl', {class: 'policy-list'}, fields), timezones, status),
    update(state) {
      if (reported !== state && !saving && !refreshing) adopt(state.policy);
      reported = state;
    },
  };
}
