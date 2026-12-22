import {field} from './editor.js';
import {el, option, panel} from './report.js';

const policyFields = [
  ['timezone', 'Report timezone', 'Controls calendar dates, period boundaries and date-bounded rules.'],
  ['inactivity_grace', 'Inactivity grace', 'The longest idle gap that compatible observations may bridge.'],
  ['rounding', 'Rounding increment', 'Round each consolidated session up once, before allocating time to local dates.'],
];

const valueLabel = (key, value) => key === 'rounding' && value === '0m' ? 'Off' : value;
export function settings(state) {
  return [panel('Accounting policy', 'These are the saved values used in reports and JSON summaries.',
    el('dl', {class: 'policy-list'}, policyFields.map(([key, title, explanation]) => el('div', null,
      el('dt', null, title), el('dd', {class: 'policy-value'}, valueLabel(key, state.policy[key])), el('dd', {class: 'record-meta'}, explanation),
    ))),
    el('p', {class: 'panel-note'}, 'Settings change how reports are calculated. They do not rewrite journal observations.'))];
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
  const durationPattern = '[1-9][0-9]*[smhd]';
  const input = (key, attrs) => el('input', {name: key, value: original[key], required: true, spellcheck: 'false', ...attrs});
  let proposed;
  edit({
    kind: 'settings', heading: 'Edit accounting policy',
    intro: 'Preview the impact in the last applied report before saving these global settings.',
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
    previewDetails: policyChanges, success: 'Accounting policy updated.',
    undo: () => ({kind: 'settings', heading: 'Undo policy change', intro: 'Preview the previous accounting policy before restoring it.',
      build: () => ({policy: original, expected: proposed}), previewDetails: policyChanges, success: 'Accounting policy restored.'}),
  });
}
