import {field} from './editor.js';
import {api, el, option, panel} from './report.js';

const policyFields = [
  ['timezone', 'Report timezone', 'Controls calendar dates, period boundaries and date-bounded rules.'],
  ['inactivity_grace', 'Inactivity grace', 'The longest idle gap that compatible observations may bridge.'],
  ['rounding', 'Rounding increment', 'Round each consolidated session up once, before allocating time to local dates.'],
];

const valueLabel = (key, value) => key === 'rounding' && value === '0m' ? 'Off' : value;
const durationPattern = '[1-9][0-9]*[smhd]';
let inlinePolicy;

export function settings(state, edit) {
  if (edit?.policySaved) {
    inlinePolicy ??= policyControls(state.policy, edit.policySaved);
    inlinePolicy.update(state);
    return [inlinePolicy.panel];
  }
  return [panel('Accounting policy', 'These are the saved values used in reports and JSON summaries.',
    el('dl', {class: 'policy-list'}, policyFields.map(([key, title, explanation]) => el('div', null,
      el('dt', null, title), el('dd', {class: 'policy-value'}, valueLabel(key, state.policy[key])), el('dd', {class: 'record-meta'}, explanation),
    ))),
    el('p', {class: 'panel-note'}, 'Settings change how reports are calculated. They do not rewrite journal observations.'))];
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

function policyChanges(before, after) {
  const current = before.policy;
  const proposed = after.policy;
  const changed = policyFields.filter(([key]) => current[key] !== proposed[key]);
  return changed.length ? el('section', {class: 'preview-sessions'}, el('h3', null, 'Policy changes'),
    el('ul', {class: 'compact-list'}, changed.map(([key, name]) => el('li', null,
      el('span', null, name), el('strong', null, `${valueLabel(key, current[key])} → ${valueLabel(key, proposed[key])}`),
    ))),
  ) : null;
}

export function settingsEditor(state, edit) {
  const original = {...state.policy};
  const zones = [...new Set(['UTC', original.timezone, ...(Intl.supportedValuesOf?.('timeZone') ?? [])])];
  const timezones = el('datalist', {id: 'iana-timezones'}, zones.map(zone => option(zone)));
  const input = (key, attrs) => el('input', {name: key, value: original[key], required: true, spellcheck: 'false', ...attrs});
  let proposed;
  edit({
    kind: 'settings', heading: 'Edit accounting policy',
    intro: 'Settings change how reports are calculated. They do not rewrite journal observations.',
    fields: [
      field('Report timezone', input('timezone', {list: timezones.id, placeholder: 'Europe/Berlin'}), 'Use an IANA timezone such as UTC or America/New_York.'),
      timezones,
      field('Inactivity grace', input('inactivity_grace', {pattern: durationPattern}), 'Enter a positive duration such as 10m. Units: s, m, h, d.'),
      field('Rounding increment', input('rounding', {pattern: `0m|${durationPattern}`}), 'Use 0m to turn rounding off.'),
    ],
    build(data) {
      proposed = Object.fromEntries(policyFields.map(([key]) => [key, data.get(key).trim()]));
      if (!proposed.timezone) throw new Error('Enter an IANA timezone.');
      if (policyFields.every(([key]) => proposed[key] === original[key])) throw new Error('Change at least one policy setting.');
      return {policy: proposed, expected: original};
    },
    allowPreview: true, previewDetails: policyChanges, success: 'Accounting policy updated.',
    undo: () => undoPolicy(original, proposed),
  });
}
