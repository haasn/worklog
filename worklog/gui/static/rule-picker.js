import {api} from './api.js';
import {el} from './dom.js';
import {fieldName, hidden, knownFields, patternField, patternName, rank} from './fields.js';
import {patternKey, valueRegex} from './patterns.js';
import {plural} from './text.js';
import {heading, showDialog} from './ui.js';

export function regexText(regex) {
  const code = el('code', {class: 'rule-regex'});
  let start = 0;
  for (const {0: token, index} of regex.matchAll(/\\[\s\S]|^\^|\$$/g)) {
    if (token.length !== 1) continue;
    code.append(regex.slice(start, index), el('span', {class: 'muted'}, token));
    start = index + 1;
  }
  code.append(regex.slice(start));
  return code;
}

const option = (field, key = patternKey(field)) => ({field, key, label: key === patternKey(field) ? fieldName(field) : patternName(key)});
const recorded = ({field, key}, {value, count}) => ({key, value, count, regex: valueRegex(field, value)});
const group = title => el('h3', null, title);
const hint = text => el('p', {class: 'muted rule-hint'}, text);

/** Search recorded values by the part of the expression that comes from the value itself. */
const valueSearch = text => text.replace(/\\[.*+?^${}()|[\]\\]|^\^|\(\/\|\$\)$|\$$/g, token => token.startsWith('\\') ? token.slice(1) : '');

/** Choose an attribute and a regex; recorded choices also provide the original value. */
export function pickRule(anchor, {key, regex = '', field, projects = '', suggestions = [], onpick}) {
  const original = key && option(patternField(key), key);
  const initial = original || (field && option(field));
  const suggested = suggestions.map(item => ({...recorded(option(item.field), item), label: fieldName(item.field)}));
  const known = new Set([...knownFields, ...suggestions.map(item => item.field)]);
  const values = new Map();
  let fields;
  let attribute;
  let draft = regex;
  let expanded = false;
  let request = 0;
  let timer;
  let selection;

  const bar = heading('', null, el('button', {type: 'button', class: 'quiet', 'aria-label': 'Close', onclick: () => dialog.close()}, '×'));
  const title = bar.querySelector('h2');
  const back = el('button', {type: 'button', class: 'accent', onclick: () => { draft = search.value; show(null); }}, '← Attributes');
  const list = el('div', {class: 'rule-options', onkeydown: move});
  const search = el('input', {type: 'text', inputmode: 'search', autocomplete: 'off', spellcheck: 'false', oninput: () => render(true), onkeydown: event => {
    if (event.isComposing || move(event) || event.key !== 'Enter' || !attribute || !search.value.trim()) return;
    event.preventDefault();
    choose(attribute.key, search.value);
  }});
  if (anchor.isConnected) anchor.focus({preventScroll: true});
  const dialog = showDialog({label: key ? 'Edit rule' : 'Add rule', className: 'rule-picker', content: [bar, back, search, list], onclose: () => {
    request++;
    clearTimeout(timer);
    if (selection) onpick(...selection);
  }});

  function choose(key, regex, value) {
    selection = [key, regex, value];
    dialog.close();
  }

  function button(className, pick, ...children) {
    return el('button', {type: 'button', class: className, onclick: pick}, children);
  }

  function move(event) {
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    if (!step || event.isComposing) return false;
    const buttons = [...list.querySelectorAll('button')];
    if (!buttons.length) return false;
    const index = event.target === search ? (step > 0 ? 0 : buttons.length - 1) : buttons.indexOf(event.target) + step;
    (buttons[index] ?? search).focus();
    event.preventDefault();
    return true;
  }

  function replaceOptions(...options) {
    const focused = list.contains(document.activeElement) && document.activeElement.textContent;
    list.replaceChildren(...options.filter(Boolean));
    if (focused) ([...list.querySelectorAll('button')].find(row => row.textContent === focused) ?? search).focus();
  }

  function show(next) {
    attribute = next;
    title.textContent = next ? `${key ? 'Edit rule · ' : ''}${next.label}` : key ? 'Edit rule' : 'Add rule';
    dialog.setAttribute('aria-label', title.textContent);
    back.hidden = !next || Boolean(field && !key);
    const placeholder = next ? 'Search or enter a regex…' : 'Search suggestions and attributes…';
    search.placeholder = placeholder;
    search.setAttribute('aria-label', placeholder);
    search.value = next ? draft : '';
    search.focus();
    if (next) search.select();
    render();
  }

  function browse(text) {
    const search = text.trim().toLowerCase();
    const matches = text => text.toLowerCase().includes(search);
    const rows = suggested.filter(({label, regex, value}) => matches(`${label} ${regex} ${value}`));
    const attributes = [...known].filter(field => !hidden.includes(field) && field !== 'title')
      .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)).map(field => option(field));
    if (original && !attributes.some(item => item.key === original.key)) attributes.unshift(original);
    if (initial && !attributes.some(item => item.key === initial.key)) attributes.unshift(initial);
    const choices = attributes.filter(({label}) => matches(label));
    replaceOptions(rows.length && group('Suggestions · Unassigned activity from the last 90 days'),
      ...rows.slice(0, expanded ? rows.length : 3).map(({key, value, regex, count, label}) =>
        button('rule-suggestion', () => choose(key, regex, value), el('small', {class: 'muted'}, label), regexText(regex),
          el('small', {class: 'muted'}, plural(count, 'entry', 'entries')))),
      !expanded && rows.length > 3 && button('accent', () => { expanded = true; browse(text); list.querySelectorAll('.rule-suggestion')[3]?.focus(); },
        `Show ${rows.length - 3} more suggestions…`),
      choices.length && group('Attributes'), ...choices.map(item => button('rule-attribute', () => show(item), item.label)),
      !rows.length && !choices.length && hint('No matches'));
  }

  function offer(typed, rows, message) {
    const seen = new Set();
    const items = rows.filter(({regex}) => !seen.has(regex) && seen.add(regex));
    const exact = items.findIndex(({regex}) => regex === typed);
    const needle = typed.trim().toLowerCase();
    const matching = ({regex, value}) => regex.toLowerCase().includes(needle) || value.toLowerCase().includes(needle);
    const shown = exact < 0 ? items.filter(matching).slice(0, 100) : items.slice(Math.max(0, exact - 99), Math.max(100, exact + 1));
    const enter = () => el('small', {class: 'muted'}, 'Enter ↵');
    const buttons = shown.map(({key, value, regex, count}) => {
      const current = typed === regex;
      return button(current ? 'rule-offer add current-rule' : 'rule-offer', () => choose(key, regex, value),
        regexText(regex), current ? enter() : el('small', {class: 'muted'}, plural(count, 'entry', 'entries')));
    });
    const custom = typed.trim() && exact < 0 && button('rule-offer add', () => choose(attribute.key, typed),
      el('span', null, 'Use ', regexText(typed)), enter());
    replaceOptions(custom, ...buttons, message && hint(message), !custom && !buttons.length && !message && hint('No matches'));
    if (document.activeElement === search) list.querySelector('.current-rule')?.scrollIntoView({block: 'nearest'});
  }

  function fetchValues(field, search = '') {
    if (field === 'branch') {
      return api(`/api/branches?${new URLSearchParams({projects})}`).then(({branches}) =>
        ({values: branches.map(({branch, count}) => ({value: branch, count})), total: branches.length}));
    }
    return api(`/api/values?${new URLSearchParams({field, projects, search})}`);
  }

  function render(debounce = false) {
    const generation = ++request;
    const current = () => dialog.open && generation === request;
    const typed = search.value;
    clearTimeout(timer);
    list.scrollTop = 0;
    if (!attribute) {
      browse(typed);
      fields ??= api('/api/fields').then(({fields}) => {
        for (const {field} of fields) known.add(field);
      }).catch(() => { fields = undefined; });
      fields.then(() => { if (current()) browse(typed); });
      return;
    }
    const choice = attribute;
    if (choice.field === 'match') {
      offer(typed, [], typed.trim() ? '' : 'Enter a regex to match across all attributes.');
      return;
    }
    const asRules = rows => rows.map(item => recorded(choice, item));
    const local = suggested.filter(row => row.key === choice.key);
    offer(typed, local, 'Loading recorded values…');
    const load = async () => {
      const {field} = choice;
      try {
        if (!values.has(field)) values.set(field, fetchValues(field).catch(error => { values.delete(field); throw error; }));
        const {values: base, total} = await values.get(field);
        if (!current()) return;
        let rows = [...asRules(base), ...local];
        const needle = valueSearch(typed.trim());
        if (needle && total > base.length && !rows.some(row => row.regex === typed)) {
          const {values: found} = await fetchValues(field, needle);
          rows = [...asRules(found), ...rows];
        }
        if (current()) offer(typed, rows);
      } catch (error) {
        if (current()) offer(typed, local, error.message);
      }
    };
    if (debounce) timer = setTimeout(load, 120);
    else load();
  }

  show(initial);
}
