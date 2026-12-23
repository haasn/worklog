import {post} from './api.js';
import {el} from './dom.js';
import {fieldName, patternName, rank} from './fields.js';
import {addRegex, patternKey, valueRegex} from './patterns.js';
import {pickRule, regexText} from './rule-picker.js';
import {describeMatches} from './text.js';
import {showDialog} from './ui.js';

/** Branches say the most about a task. */
const order = field => field === 'branch' ? -1 : rank(field);

/**
 * Ask which attributes of sessions should also be matched from now on.
 *
 * Calls `onsubmit` with the new patterns, or with null to leave them alone,
 * which includes when there is nothing to ask. `action` names the button for a
 * number of rules, and `describe` adds to what they match. With `owner`, only
 * that project of the sessions counts.
 */
export async function askRules(anchor, {title, action, describe = () => '', patterns = {}, projects = [], ids, owner, onsubmit}) {
  // If the sessions have changed, labelling them fails with the same message.
  const {attributes} = await post('/api/evidence', {ids, patterns, projects, ...(owner && {project_id: owner})}).catch(() => ({attributes: []}));
  if (!attributes.length) return onsubmit(null);
  const submit = el('button', {class: 'primary'});
  const matches = el('p', {class: 'hint', 'aria-live': 'polite'});
  let generation = 0;
  let timer;

  const chosen = () => rows.filter(row => row.box.checked);
  const added = (base = {}) => chosen().reduce((result, {rule: {key, regex}}) => addRegex(result, key, regex), base);
  function update() {
    const count = chosen().length;
    submit.textContent = action(count);
    const request = ++generation;
    clearTimeout(timer);
    matches.textContent = '';
    if (count) timer = setTimeout(async () => {
      let text;
      try {
        const result = await post('/api/match', {patterns: added(), projects});
        text = describeMatches(result, count > 1) + describe(result);
      } catch (error) {
        text = error.message;
      }
      if (request === generation) matches.textContent = text;
    }, 150);
  }

  const rows = attributes.sort((a, b) => order(a.field) - order(b.field) || b.count - a.count).map(({field, value, count}) => {
    const rule = {key: patternKey(field), regex: valueRegex(field, value)};
    const change = el('button', {type: 'button', class: 'quiet evidence-regex', hidden: true, 'aria-haspopup': 'dialog',
      'aria-label': `Edit rule for ${fieldName(field)} ${value}`, onclick: () => pickRule(change, {...rule, projects: projects.join(), onpick: (key, regex) => {
        Object.assign(rule, {key, regex});
        showRule();
        update();
      }})});
    const box = el('input', {type: 'checkbox', onchange: () => { change.hidden = !box.checked; update(); }});
    function showRule() {
      change.replaceChildren(el('small', {class: 'muted'}, patternName(rule.key)), regexText(rule.regex));
    }
    showRule();
    return {field, rule, box, node: el('li', null, el('label', {class: 'check'}, box, el('span', {class: 'evidence-value'}, value),
      el('small', {class: 'muted'}, `×${count.toLocaleString()}`)), change)};
  });
  const groups = [...Map.groupBy(rows, row => row.field)].map(([field, items]) =>
    el('section', null, el('h3', null, fieldName(field)), el('ul', null, items.map(row => row.node))));
  const content = el('form', {onsubmit: event => {
    event.preventDefault();
    dialog.close();
    onsubmit(chosen().length ? added(patterns) : null);
  }}, el('header', {class: 'dialog-header'}, el('h2', null, title)),
  el('div', {class: 'dialog-body'}, el('div', {class: 'evidence-groups'}, groups), matches),
  el('footer', {class: 'dialog-footer'}, el('span', {class: 'spacer'}), el('button', {type: 'button', onclick: () => dialog.close()}, 'Cancel'), submit));
  update();
  const focus = anchor.dataset.focus;
  const place = anchor.isConnected ? anchor : focus && document.querySelector(`[data-focus="${CSS.escape(focus)}"]`);
  if (place) place.focus({preventScroll: true});
  const dialog = showDialog({label: title, className: 'sheet rule-evidence', content, onclose: () => {
    generation++;
    clearTimeout(timer);
  }});
  submit.focus();
}
