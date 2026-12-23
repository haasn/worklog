import {el} from './dom.js';
import {sourceName} from './fields.js';
import {edit, state} from './state.js';
import {showDialog} from './ui.js';

const path = {key: 'path', label: 'Path', placeholder: 'Default location'};
const account = [{key: 'username', label: 'Username'}, {key: 'instance', label: 'Instance', placeholder: 'Default instance'}];
const backfill = {key: 'backfill_days', label: 'First import, in days', type: 'number', min: 1, max: 36500, placeholder: '30'};
const options = {
  activitywatch: [
    {key: 'port', label: 'Port', type: 'number', min: 1, max: 65535, placeholder: '5600'},
    {key: 'window_title', label: 'Also show these parts of window titles', lines: true, regex: true, hint: 'Regular expressions, one per line. For parts which no project or task matches.'},
    {key: 'window_id', label: 'Show full titles of these apps', lines: true, regex: true, hint: 'Regular expressions, one per line.'},
    {key: 'ignore', label: 'Never record windows with these titles', lines: true, regex: true, hint: 'Regular expressions, one per line. Windows already recorded stay.'},
  ],
  firefox: [{...path, label: 'Profile', placeholder: 'All profiles'},
    {key: 'match', label: 'Also record these pages', lines: true, regex: true, hint: 'Regular expressions for the address or title, one per line. Pages matched by a project are always recorded, and no others.'},
    {key: 'ignore', label: 'Never record these pages', lines: true, regex: true, hint: 'Regular expressions, one per line. They also apply to pages matched by a project.'}],
  claude: [{key: 'path', label: 'Config directories', lines: true, hint: 'One per line, by default only ~/.claude. Add those of your other accounts.'}],
  fish: [path], pi: [path], zed: [path],
  git: [{...path, placeholder: 'The directory of your repositories'}, {key: 'identities', label: 'Only updates by', lines: true, hint: 'Your email addresses, one per line. Leave empty for everyone.'},
    {key: 'trailers', label: 'Trailers of commit messages to record', lines: true, hint: 'One per line, by default fixes, closes and see-also.'},
    {key: 'inherit', label: 'Trailers which apply to the whole commit and branch', lines: true, hint: 'One per line, such as sponsored-by. Work from before a commit had them counts too.'}],
  github: account, gitlab: [...account, backfill], forgejo: [...account, backfill],
};
const interval = {key: 'interval', label: 'At most every', placeholder: 'Every import, or for example 12h'};
const list = value => value === undefined ? [] : [value].flat();

function readOption({type, lines, regex}, text) {
  if (lines) {
    const values = text.split('\n').map(line => line.trim()).filter(Boolean);
    return !values.length ? undefined : regex && values.length === 1 ? values[0] : values;
  }
  if (!text.trim()) return undefined;
  return type === 'number' ? Number(text) : text.trim();
}

function editSource({name, value, token}) {
  const label = sourceName(name);
  const old = {...value};
  const enabled = el('input', {type: 'checkbox', checked: value ? value.enabled !== false : true});
  const fields = [...options[name], interval].map(option => {
    const text = list(old[option.key]).join('\n');
    const input = option.lines ? el('textarea', {rows: Math.min(Math.max(list(old[option.key]).length, 2), 6), spellcheck: 'false'}, text)
      : el('input', {type: option.type ?? 'text', min: option.min, max: option.max, placeholder: option.placeholder, value: text, spellcheck: 'false', autocomplete: 'off'});
    return {option, input, node: el('label', {class: 'field'}, el('span', null, option.label), input, option.hint && el('small', null, option.hint))};
  });
  const problem = el('p', {class: 'problem', role: 'alert', hidden: true});
  const submit = el('button', {type: 'submit', class: 'primary'}, 'Save changes');
  const form = el('form', {onsubmit: async event => {
    event.preventDefault();
    const result = {...old, enabled: enabled.checked};
    for (const {option, input} of fields) {
      const entered = readOption(option, input.value);
      if (entered === undefined) delete result[option.key];
      else result[option.key] = entered;
    }
    problem.hidden = true;
    submit.disabled = true;
    try {
      await edit(`Saved ${label}`, ['config', {changes: [{table: ['source', name], value: result, expected: value}]}]);
      dialog.close();
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
    } finally {
      submit.disabled = false;
    }
  }},
  el('header', {class: 'dialog-header'}, el('h2', null, label)),
  el('div', {class: 'dialog-body'},
    el('label', {class: 'row source-automatic'}, enabled, 'Import automatically'), fields.map(({node}) => node),
    token !== undefined && el('p', {class: 'hint source-token'}, token === null ? 'The file with your tokens is invalid.' : token ? 'An API token is saved. ' : 'Without an API token, only public activity is imported. ',
      token !== null && ['Set one with ', el('code', null, `worklog auth ${name}`), '.']),
    problem),
  el('footer', {class: 'dialog-footer'}, el('span', {class: 'spacer'}), el('button', {type: 'button', class: 'quiet', onclick: () => dialog.close()}, 'Cancel'), submit));
  const dialog = showDialog({label, content: form, className: 'sheet source-editor'});
}

export const sourceList = () => el('ul', {class: 'card source-list'}, state.report.config.sources.map(source => {
  const {name, value, token} = source;
  const automatic = value && value.enabled !== false;
  const status = !value ? 'Not set up' : automatic ? 'Automatic' : 'Manual';
  const details = [value?.username, value?.interval && `every ${value.interval}`, value && token && 'with token'].filter(Boolean);
  return el('li', null, el('button', {type: 'button', class: 'source-entry', 'aria-haspopup': 'dialog', 'data-focus': `source-${name}`, onclick: () => editSource(source)},
    el('strong', null, sourceName(name)),
    el('span', {class: 'muted source-summary'}, el('span', {class: automatic && 'accent'}, status), details.length ? ` · ${details.join(' · ')}` : null),
    el('span', {class: 'source-chevron muted', 'aria-hidden': 'true'}, '›')));
}));
