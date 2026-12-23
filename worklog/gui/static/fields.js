import {api} from './api.js';
import {palette} from './colors.js';
import {openPicker} from './picker.js';
import {timezone} from './state.js';
import {formatDate, localDate} from './time.js';

const names = {
  match: 'Anything', project: 'Detected project', source: 'Source', machine: 'Machine', type: 'Event type', branch: 'Branch',
  repository: 'Repository', 'data.cwd': 'Directory', 'data.directory': 'Directory (other)', 'data.app': 'App',
  'data.program': 'Program', 'data.args': 'Arguments', 'data.command': 'Command', 'data.file': 'File', 'data.files': 'Changed file',
  'data.text': 'Prompt or comment', 'data.url': 'Link', 'data.subject': 'Commit subject', 'data.component': 'Component', 'data.sponsored-by': 'Sponsor', 'data.fixes': 'Fixes',
  'data.closes': 'Closes', 'data.see-also': 'See also', 'data.worktree': 'Worktree', 'data.item_title': 'Issue or pull request title',
  'data.page': 'Web page', 'data.page_title': 'Web page title', 'data.title_matches': 'Window title', title: 'Window title', 'data.category': 'App category',
  'data.item_kind': 'Issue or pull request', 'data.item_number': 'Issue or pull request number',
};
// The same as `repository`, and its ID.
export const hidden = ['data.repository', 'data.repository_id'];
export const knownFields = Object.keys(names);
export const rank = field => knownFields.includes(field) ? knownFields.indexOf(field) : knownFields.length;

export const fieldName = field => names[field] ?? (field === 'data.repository' ? names.repository : field);

const sources = {activitywatch: 'ActivityWatch', claude: 'Claude', firefox: 'Firefox', fish: 'Fish', forgejo: 'Forgejo', git: 'Git', github: 'GitHub', gitlab: 'GitLab', pi: 'Pi', zed: 'Zed'};
export const sourceName = name => sources[name] ?? name;

const aliases = {window_title: 'data.title_matches', window_id: 'data.app', title: 'data.title_matches'};

/** Find recorded values of a pattern's attribute, without its optional source qualifier. */
export function patternField(key) {
  const attribute = key.slice(key.indexOf('.') + 1);
  return Object.hasOwn(aliases, attribute) ? aliases[attribute] : knownFields.includes(attribute) ? attribute : `data.${attribute}`;
}

/** Name the attribute of a pattern, which can be limited to a source and leaves out `data.`. */
export function patternName(key) {
  const [attribute, source] = key.split(/\.(.*)/s, 2).reverse();
  const name = names[patternField(key)] ?? attribute;
  return source ? `${sourceName(source)} ${name.toLowerCase()}` : name;
}

export function nextColor(records) {
  const used = color => records.filter(row => row.color === color).length;
  return palette.reduce((best, color) => used(color) < used(best) ? color : best);
}

/** Choose one of the values of an attribute. With `onregex`, what is typed is a regular expression to use instead. */
export function pickValue(anchor, {field, projects = '', onpick, onregex}) {
  const typed = (text, total) => onregex && text ?
    [{label: text, code: true, detail: `matches ${total.toLocaleString()}`, pick: () => onregex(field, text)}] : [];
  openPicker(anchor, {
    label: fieldName(field), placeholder: onregex ? `${fieldName(field)} or regular expression…` : `${fieldName(field)}…`,
    items: async text => {
      if (field === 'branch' && onregex) {
        const {branches} = await api(`/api/branches?${new URLSearchParams({regex: text, projects})}`);
        return [...typed(text, branches.length), ...branches.slice(0, 100).map(({branch, last}) =>
          ({label: branch, detail: formatDate(localDate(new Date(last), timezone()), {day: 'numeric', month: 'short', year: 'numeric'}), heading: text ? 'Exactly' : null, pick: () => onpick(field, branch)}))];
      }
      const {values, total} = await api(`/api/values?${new URLSearchParams({field, [onregex ? 'regex' : 'search']: text, projects})}`);
      return [...typed(text, total),
        ...values.map(({value, count}) => ({label: value, detail: count.toLocaleString(), heading: onregex && text ? 'Exactly' : null, pick: () => onpick(field, value)}))];
    },
    create: text => !onregex && text.includes('*') ? {label: `Use “${text}”`, pick: () => onpick(field, text)} : null,
  });
}

/** Choose an attribute, then one of its values. */
export function pickAttribute(anchor, {extra = [], exclude = [], projects = '', placeholder = 'Attribute…', onpick, onregex}) {
  const loading = api('/api/fields');
  const next = field => pickValue(anchor, {field, projects, onpick, onregex});
  openPicker(anchor, {
    label: 'Attribute', placeholder,
    items: async search => [...extra, ...(await loading).fields.filter(({field}) => !hidden.includes(field) && !exclude.includes(field))
      .sort((a, b) => rank(a.field) - rank(b.field))
      .map(item => ({label: fieldName(item.field), detail: `${item.distinct.toLocaleString()} values`, pick: () => next(item.field)}))]
      .filter(item => item.label.toLowerCase().includes(search.toLowerCase())),
  });
}
