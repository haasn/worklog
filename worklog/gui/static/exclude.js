/** Rules for activity which is not work. */
import {post} from './api.js';
import {el} from './dom.js';
import {pickAttribute, patternName} from './fields.js';
import {addRegex, addValue, listPatterns, patternKey, patternTable, removeRegex} from './patterns.js';
import {closePopover, openPopover} from './picker.js';
import {edit, project, state} from './state.js';

/** Save all rules as a single edit. */
export const saveExclusions = patterns => ['config', {changes: [
  {table: ['exclude'], value: Object.keys(patterns).length ? patternTable(patterns) : null, expected: state.report.config.exclude}]}];

/** Warn about activity which would no longer count for a project. */
export function describeLoss({claimed}) {
  if (!claimed.length) return '';
  const parts = claimed.map(({project_id: id, count}) => `${count.toLocaleString()} of ${project(id)?.name ?? id}`);
  return `. This includes ${parts.join(', ')}, which would no longer count.`;
}

/** Never count activity with a value of an attribute. */
export const excludeValue = (field, value) =>
  edit(`Never counting ${value}`, saveExclusions(addValue(state.report.exclude, field, value))).catch(() => {});

/** Edit a rule, or add one if `old` is missing. */
function ruleForm(anchor, {key = '', regex = '', old}) {
  const attribute = el('input', {class: 'pattern-key', value: key === 'match' ? '' : key, placeholder: 'Anything', 'aria-label': 'Attribute, such as cwd or git.branch',
    spellcheck: 'false', autocomplete: 'off', oninput: () => preview()});
  const expression = el('input', {class: 'pattern-regex', value: regex, required: true, placeholder: 'Regular expression', 'aria-label': 'Regular expression',
    spellcheck: 'false', autocomplete: 'off', oninput: () => preview()});
  const matches = el('p', {class: 'hint', 'aria-live': 'polite'});
  const others = old ? removeRegex(state.report.exclude, old.key, old.regex) : state.report.exclude;
  const add = patterns => addRegex(patterns, attribute.value.trim() || 'match', expression.value);
  let generation = 0;
  let timer;
  function preview() {
    const request = ++generation;
    clearTimeout(timer);
    matches.textContent = '';
    if (expression.value) timer = setTimeout(async () => {
      const text = await post('/api/match', {patterns: add({})}).then(
        result => `Matches ${result.count.toLocaleString()} ${result.count === 1 ? 'entry' : 'entries'}${describeLoss(result)}`, error => error.message);
      if (request === generation) matches.textContent = text;
    }, 150);
  }
  const save = (message, patterns) => {
    closePopover();
    edit(message, saveExclusions(patterns)).catch(() => {});
  };
  openPopover(anchor, el('form', {class: 'rules', onsubmit: event => {
    event.preventDefault();
    save('Saved what is never counted', add(others));
  }}, el('strong', null, 'Never count'), el('div', {class: 'pattern-form'}, attribute, expression), matches,
  el('div', {class: 'editor-actions'}, old && el('button', {type: 'button', class: 'danger', onclick: () => save('Removed the rule', others)}, 'Remove'),
    el('span', {class: 'spacer'}), el('button', {type: 'button', onclick: closePopover}, 'Cancel'), el('button', {class: 'primary'}, 'Save'))),
  {label: 'Never count'});
  preview();
  expression.focus();
}

/** All rules, each of which can be edited. */
export function exclusionList() {
  return el('section', {class: 'card padded'}, el('div', {class: 'chips'},
    listPatterns(state.report.exclude).map(rule => el('button', {type: 'button', class: 'label', 'data-focus': `exclude-${rule.key}-${rule.regex}`, 'aria-haspopup': 'dialog',
      onclick: event => ruleForm(event.currentTarget, {...rule, old: rule})}, el('span', {class: 'muted'}, patternName(rule.key)), el('code', null, rule.regex))),
    el('button', {type: 'button', class: 'label empty-label', 'data-focus': 'exclude-value', 'aria-haspopup': 'listbox', onclick: event => {
      const anchor = event.currentTarget;
      pickAttribute(anchor, {placeholder: 'Never count by…', onpick: (field, value) => ruleForm(anchor, listPatterns(addValue({}, field, value))[0]),
        onregex: (field, regex) => ruleForm(anchor, {key: patternKey(field), regex})});
    }}, '+ Recorded value'),
    el('button', {type: 'button', class: 'label empty-label', 'data-focus': 'exclude-pattern', 'aria-haspopup': 'dialog', onclick: event => ruleForm(event.currentTarget, {})}, '+ Pattern')));
}
