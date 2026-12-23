/** Rules for activity which is not work. */
import {api, post} from './api.js';
import {el} from './dom.js';
import {patternName} from './fields.js';
import {addRegex, addValue, listPatterns, patternTable, removeRegex} from './patterns.js';
import {pickRule, regexText} from './rule-picker.js';
import {edit, project, state} from './state.js';
import {describeMatches} from './text.js';
import {heading, showDialog} from './ui.js';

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

function confirmRule(key, regex, old) {
  const matches = el('p', {class: 'hint', 'aria-live': 'polite'}, 'Checking what this matches…');
  const submit = el('button', {class: 'primary'}, 'Save rule');
  const content = el('form', {onsubmit: event => {
    event.preventDefault();
    const base = state.report.exclude;
    const others = old ? removeRegex(base, old.key, old.regex) : base;
    dialog.close();
    edit('Saved what is never counted', saveExclusions(addRegex(others, key, regex))).catch(() => {});
  }}, el('header', {class: 'dialog-header'}, el('h2', null, 'Never count')),
  el('div', {class: 'dialog-body'}, el('div', {class: 'exclusion-pattern'}, el('small', {class: 'muted'}, patternName(key)), regexText(regex)), matches),
  el('footer', {class: 'dialog-footer'}, el('span', {class: 'spacer'}),
    el('button', {type: 'button', onclick: () => dialog.close()}, 'Cancel'), submit));
  const dialog = showDialog({label: 'Never count', className: 'sheet exclusion-confirm', content});
  post('/api/match', {patterns: addRegex({}, key, regex)}).then(result => {
    if (dialog.open) matches.textContent = describeMatches(result) + describeLoss(result);
  }, error => {
    if (dialog.open) matches.textContent = error.message;
  });
}

/** All rules, each of which can be edited. */
export function exclusionList() {
  const rules = listPatterns(state.report.exclude);
  const add = el('button', {type: 'button', class: 'add', 'data-focus': 'exclude-pattern', 'aria-haspopup': 'dialog', onclick: async () => {
    add.disabled = true;
    const {suggestions} = await api('/api/suggestions').catch(() => ({suggestions: []}));
    add.disabled = false;
    if (add.isConnected) pickRule(add, {suggestions, onpick: (key, regex) => confirmRule(key, regex)});
  }}, '＋ Rule');
  return el('section', {class: 'card padded exclusion-list'}, heading('Rules', rules.length, add),
    rules.length ? el('ul', {class: 'exclusion-rows'}, rules.map(rule => el('li', {class: 'row'},
      el('button', {type: 'button', class: 'exclusion-pattern', 'data-focus': `exclude-${rule.key}-${rule.regex}`, 'aria-haspopup': 'dialog',
        onclick: event => pickRule(event.currentTarget, {...rule, onpick: (key, regex) => confirmRule(key, regex, rule)})},
      el('small', {class: 'muted'}, patternName(rule.key)), regexText(rule.regex)),
      el('button', {type: 'button', class: 'quiet danger', 'aria-label': `Remove ${patternName(rule.key)} ${rule.regex}`,
        onclick: () => edit('Removed the rule', saveExclusions(removeRegex(state.report.exclude, rule.key, rule.regex))).catch(() => {})}, '×'))))
      : el('p', {class: 'muted'}, 'No rules yet.'));
}
