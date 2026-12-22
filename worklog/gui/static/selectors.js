import {api} from './api.js';
import {el} from './dom.js';

export const selectorLabels = {
  project: 'Project', branch: 'Branch', repository: 'Repository', source: 'Source',
  machine: 'Machine', type: 'Event type',
};

// The API uses Python fnmatch; backslash is not a glob escape.
export const exactGlob = value => value.replace(/[*?[]/g, character => `[${character}]`);
const hasGlob = value => /[*?[]/.test(value);
const regexLiteral = value => [...value].map(character => `\\u{${character.codePointAt(0).toString(16)}}`).join('');

export function globMatcher(pattern) {
  // Match project names locally to scope the catalog and tasks by the same glob as the report.
  let regex = '';
  for (let index = 0; index < pattern.length;) {
    const character = String.fromCodePoint(pattern.codePointAt(index));
    index += character.length;
    if (character === '*') regex += '.*';
    else if (character === '?') regex += '.';
    else if (character === '[') {
      const negate = pattern[index] === '!';
      const start = index + Number(negate);
      const end = pattern.indexOf(']', start + Number(pattern[start] === ']'));
      if (end < 0) {
        regex += regexLiteral(character);
        continue;
      }
      const members = [...pattern.slice(start, end)];
      let ranges = '';
      for (let offset = 0; offset < members.length;) {
        if (members[offset + 1] === '-' && offset + 2 < members.length) {
          const first = members[offset];
          const last = members[offset + 2];
          if (first.codePointAt(0) <= last.codePointAt(0)) ranges += `${regexLiteral(first)}-${regexLiteral(last)}`;
          offset += 3;
        } else ranges += regexLiteral(members[offset++]);
      }
      regex += ranges ? `[${negate ? '^' : ''}${ranges}]` : negate ? '.' : '(?!)';
      index = end + 1;
    } else regex += regexLiteral(character);
  }
  const full = new RegExp(`^${regex}(?!.)`, 'su');
  return value => typeof value === 'string' && full.test(value);
}

export function projectScope(text, literal, projects) {
  if (!text && literal === undefined) return null;
  const exact = literal ?? (hasGlob(text) ? undefined : projects.includes(text) ? text :
    projects.find(project => project.toLowerCase() === text.toLowerCase()));
  if (exact !== undefined) return {text, exact, pattern: exactGlob(exact), matches: value => value === exact};
  const pattern = hasGlob(text) ? text : `*${exactGlob(text)}*`;
  return {text, pattern, matches: globMatcher(pattern)};
}

export function selectorCatalog() {
  const cache = new Map();
  function get(project) {
    if (!cache.has(project)) {
      const query = project == null ? '' : `?${new URLSearchParams({project})}`;
      cache.set(project, api(`/api/selectors${query}`).then(result => result.values).catch(error => {
        cache.delete(project);
        throw error;
      }));
    }
    return cache.get(project);
  }
  async function scoped(scope) {
    if (!scope) return get();
    if (scope.exact !== undefined) return get(scope.exact);
    const {project} = await get();
    const result = await Promise.all(project.filter(scope.matches).map(get));
    const merged = new Map([['project', new Set(project)]]);
    for (const values of result) {
      for (const [key, items] of Object.entries(values)) {
        if (!merged.has(key)) merged.set(key, new Set());
        for (const item of items) merged.get(key).add(item);
      }
    }
    return Object.fromEntries([...merged].map(([key, values]) => [key, [...values].sort()]));
  }
  return {get, scoped};
}

let nextInput = 0;

export function observedInput(label, {choices, value, literal, onchange, ...attrs}) {
  const id = `observed-${++nextInput}`;
  const input = el('input', {id, value: literal ?? value, type: 'text', autocomplete: 'off', spellcheck: 'false', ...attrs});
  const list = el('div', {id: `${id}-choices`, class: 'observed-choices', hidden: true});
  const toggle = el('button', {class: 'observed-toggle', type: 'button', 'aria-label': `Observed ${label.toLowerCase()} choices`,
    'aria-controls': list.id, 'aria-expanded': 'false'}, '▾');
  const fieldLabel = el('label', {for: id, class: 'observed-label'}, label);
  const field = el('div', {class: 'field observed-field'}, fieldLabel, el('div', {class: 'observed-control'}, input, toggle), list);
  let generation = 0;
  function close() {
    generation++;
    list.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
  }
  async function show({filter = '', focus = false} = {}) {
    const request = ++generation;
    list.hidden = false;
    toggle.setAttribute('aria-expanded', 'true');
    list.replaceChildren(el('p', {role: 'status'}, 'Loading observed values…'));
    try {
      const values = await choices();
      if (request !== generation) return;
      const matches = values.filter(item => item.toLowerCase().includes(filter.toLowerCase()));
      const buttons = matches.slice(0, 100).map(item => el('button', {type: 'button', title: item, onclick: () => {
        set(item, true);
        close();
        onchange?.();
        input.focus();
      }}, item));
      list.replaceChildren(...buttons, ...(!matches.length || matches.length > buttons.length ? [el('p', {role: 'status'},
        matches.length ? 'Type to narrow the choices.' : 'No observed values found. You can still type a value.')] : []));
      if (focus && buttons.length) buttons[0].focus();
    } catch {
      if (request === generation) list.replaceChildren(el('p', {role: 'status'}, 'Observed values are unavailable. You can still type a value.'));
    }
  }
  function set(value, exact = false) {
    literal = exact ? value : undefined;
    input.value = value;
  }
  input.addEventListener('input', () => {
    literal = undefined;
    onchange?.();
    if (!list.hidden) show({filter: input.value});
  });
  toggle.addEventListener('click', () => list.hidden ? show() : close());
  field.addEventListener('focusout', event => { if (!field.contains(event.relatedTarget)) close(); });
  field.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !list.hidden) {
      event.preventDefault();
      event.stopPropagation();
      close();
      input.focus();
    } else if (event.key === 'ArrowDown' && event.target === input) {
      event.preventDefault();
      show({filter: literal === undefined ? input.value : '', focus: true});
    }
  });
  return {field, input, set, text: () => literal ?? input.value.trim(), literal: () => literal,
    pattern: () => literal === undefined ? input.value.trim() : exactGlob(literal)};
}

export const isDataKey = key => key.startsWith('data.') && key.split('.').slice(1).every(part => part.trim());
