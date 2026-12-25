/** Rules for activity which is not work. */
import {api, post} from './api.js';
import {el} from './dom.js';
import {patternName} from './fields.js';
import {addRegex, addValue, listPatterns, patternTable, removeRegex} from './patterns.js';
import {pickRule, regexText} from './rule-picker.js';
import {edit, project, state, update} from './state.js';
import {describeMatches} from './text.js';
import {heading, showSheet} from './ui.js';

const exclusionTable = patterns => Object.keys(patterns).length ? patternTable(patterns) : null;

/** Change the rules as they are by then as a single edit. */
export const saveExclusions = change => ({exclude, config}) => ['config', {changes: [
  {table: ['exclude'], value: exclusionTable(change(exclude)), expected: config.exclude}]}];

/** Warn about activity which would no longer count for a project. */
export function describeLoss({claimed}) {
  if (!claimed.length) return '';
  const parts = claimed.map(({project_id: id, count}) => `${count.toLocaleString()} of ${project(id)?.name ?? id}`);
  return `. This includes ${parts.join(', ')}, which would no longer count.`;
}

/** Never count activity with a value of an attribute. */
export const excludeValue = (field, value) =>
  edit(`Never counting ${value}`, saveExclusions(patterns => addValue(patterns, field, value))).catch(() => {});

function confirmRule(key, regex, old) {
  const matches = el('p', {class: 'hint', 'aria-live': 'polite'}, 'Checking what this matches…');
  const {dialog} = showSheet({label: 'Never count', className: 'exclusion-confirm', action: 'Save rule',
    content: [el('div', {class: 'exclusion-pattern'}, el('small', {class: 'muted'}, patternName(key)), regexText(regex)), matches],
    onsubmit: dialog => {
      dialog.close();
      edit('Saved what is never counted', saveExclusions(patterns =>
        addRegex(old ? removeRegex(patterns, old.key, old.regex) : patterns, key, regex))).catch(() => {});
    }});
  post('/api/match', {patterns: addRegex({}, key, regex)}).then(result => {
    if (dialog.open) matches.textContent = describeMatches(result) + describeLoss(result);
  }, error => {
    if (dialog.open) matches.textContent = error.message;
  });
}

/** Remove a rule from the list at once, before the report without it is ready. */
function removeRule({key, regex}) {
  const remove = patterns => removeRegex(patterns, key, regex);
  edit('Removed the rule', saveExclusions(remove)).catch(() => {});
  const exclude = remove(state.report.exclude);
  state.report = {...state.report, exclude, config: {...state.report.config, exclude: exclusionTable(exclude)}};
  update();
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
        onclick: () => removeRule(rule)}, '×'))))
      : el('p', {class: 'muted'}, 'No rules yet.'));
}
