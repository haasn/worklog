import {post} from './api.js';
import {el} from './dom.js';
import {fieldName, rank} from './fields.js';
import {addRegex, addValue, listPatterns} from './patterns.js';
import {closePopover, openPopover} from './picker.js';

/** Branches say the most about a task. */
const order = field => field === 'branch' ? -1 : rank(field);

/**
 * Ask which attributes of sessions should also identify their task from now on.
 *
 * `task` is a record or a draft of one. Calls `onsubmit` with its new patterns,
 * or with null to leave them alone, which includes when there is nothing to ask.
 * With `owner`, only that project of the sessions counts.
 */
export async function askRules(anchor, {task, ids, owner, onsubmit}) {
  const {patterns = {}, projects = []} = task;
  // If the sessions have changed, labelling them fails with the same message.
  const {attributes} = await post('/api/evidence', {ids, patterns, projects, ...(owner && {project_id: owner})}).catch(() => ({attributes: []}));
  if (!attributes.length) return onsubmit(null);
  const submit = el('button', {class: 'primary'});
  const matches = el('p', {class: 'hint', 'aria-live': 'polite'});
  let generation = 0;
  let timer;

  const chosen = () => rows.filter(row => row.box.checked && row.input.value);
  const added = (base = {}) => chosen().reduce((result, row) => addRegex(result, row.key, row.input.value), base);
  function update() {
    const count = chosen().length;
    submit.textContent = count ? `Label and add ${count} ${count === 1 ? 'rule' : 'rules'}` : 'Label only';
    const request = ++generation;
    clearTimeout(timer);
    matches.textContent = '';
    if (count) timer = setTimeout(async () => {
      let text;
      try {
        const result = await post('/api/match', {patterns: added(), projects});
        text = `${count === 1 ? 'Matches' : 'Together, they match'} ${result.count.toLocaleString()} ${result.count === 1 ? 'entry' : 'entries'}`;
      } catch (error) {
        text = error.message;
      }
      if (request === generation) matches.textContent = text;
    }, 150);
  }

  const rows = attributes.sort((a, b) => order(a.field) - order(b.field) || b.count - a.count).map(({field, value, count}) => {
    const [{key, regex}] = listPatterns(addValue({}, field, value));
    const input = el('input', {class: 'pattern-regex', value: regex, hidden: true, spellcheck: 'false', autocomplete: 'off',
      'aria-label': `Regular expression for ${fieldName(field)} ${value}`, oninput: update});
    const box = el('input', {type: 'checkbox', onchange: () => { input.hidden = !box.checked; update(); }});
    return {field, key, box, input, node: el('li', null, el('label', {class: 'check'}, box, el('span', {class: 'rule-value'}, value),
      el('small', {class: 'muted'}, `×${count.toLocaleString()}`)), input)};
  });
  const groups = [...Map.groupBy(rows, row => row.field)].map(([field, items]) =>
    el('section', null, el('h3', null, fieldName(field)), el('ul', null, items.map(row => row.node))));
  const content = el('form', {class: 'rules', onsubmit: event => {
    event.preventDefault();
    closePopover();
    onsubmit(chosen().length ? added(patterns) : null);
  }}, el('strong', null, `Also detect ${task.name} by…`), el('div', {class: 'rule-groups'}, groups), matches,
  el('div', {class: 'editor-actions'}, el('span', {class: 'spacer'}), el('button', {type: 'button', onclick: closePopover}, 'Cancel'), submit));
  update();
  const place = anchor.isConnected ? anchor : document.querySelector(`[data-focus="${CSS.escape(anchor.dataset.focus)}"]`);
  openPopover(place ?? document.body, content, {label: 'Rules for the task'});
  submit.focus();
}
