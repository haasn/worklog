import {api} from './api.js';
import {openPicker} from './picker.js';

const names = {
  project: 'Detected project', source: 'Source', machine: 'Machine', type: 'Event type', branch: 'Branch',
  repository: 'Repository', 'data.cwd': 'Directory', 'data.directory': 'Directory (other)', 'data.app': 'App',
  'data.program': 'Command', 'data.title_matches': 'Window title', 'data.category': 'App category',
  'data.item_kind': 'Issue or pull request', 'data.item_number': 'Issue or pull request number',
};
// The same as `repository`, and its ID.
export const hidden = ['data.repository', 'data.repository_id'];
const order = Object.keys(names);
export const rank = field => order.includes(field) ? order.indexOf(field) : order.length;

export const fieldName = field => names[field] ?? (field === 'data.repository' ? names.repository : field);

// Fixed order; chosen to be told apart with color vision deficiencies.
const palette = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];

export function nextColor(records) {
  const used = color => records.filter(row => row.color === color).length;
  return palette.reduce((best, color) => used(color) < used(best) ? color : best);
}

/** Choose an attribute, then one of its values. */
export function pickAttribute(anchor, {extra = [], exclude = [], projects = '', custom = false, placeholder = 'Attribute…', onpick}) {
  const loading = api('/api/fields');
  const pickValue = ({field}) => openPicker(anchor, {
    label: fieldName(field), placeholder: `${fieldName(field)}…`,
    items: async search => (await api(`/api/values?${new URLSearchParams({field, search, projects})}`)).values
      .map(({value, count}) => ({label: value, detail: count.toLocaleString(), pick: () => onpick(field, value)})),
    create: text => custom || text.includes('*') ? {label: `Use “${text}”`, pick: () => onpick(field, text)} : null,
  });
  openPicker(anchor, {
    label: 'Attribute', placeholder,
    items: async search => [...extra, ...(await loading).fields.filter(({field}) => !hidden.includes(field) && !exclude.includes(field))
      .sort((a, b) => rank(a.field) - rank(b.field))
      .map(item => ({label: fieldName(item.field), detail: `${item.distinct.toLocaleString()} values`, pick: () => pickValue(item)}))]
      .filter(item => item.label.toLowerCase().includes(search.toLowerCase())),
  });
}
