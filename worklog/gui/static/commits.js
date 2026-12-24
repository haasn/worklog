import {api} from './api.js';
import {el} from './dom.js';
import {openPopover} from './picker.js';
import {timezone} from './state.js';
import {formatDate, localDate} from './time.js';

// At least one letter and digit, to exclude numbers and most words.
const HASH = /\b((?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,40})\b/;

function describe({project, hash, subject, date, trailers, branches, tip}) {
  return el('section', null, el('b', null, subject || hash),
    el('small', null, `${project} · ${hash.slice(0, 10)} · ${formatDate(localDate(new Date(date), timezone()), {day: 'numeric', month: 'short', year: 'numeric'})}`),
    branches.length > 0 && el('small', null, `${tip ? 'Branch' : 'Contained in'} ${branches.join(', ')}`),
    Object.entries(trailers).map(([name, values]) => el('small', null, `${name}: ${values.join(', ')}`)));
}

async function showCommit(anchor, hash, project) {
  const body = el('div', null, el('p', {class: 'hint'}, 'Looking up…'));
  openPopover(anchor, body, {label: `Commit ${hash}`, className: 'commit-details', room: 160});
  try {
    const {commits} = await api(`/api/commit?${new URLSearchParams({hash, project})}`);
    body.replaceChildren(...commits.length ? commits.map(describe) : [el('p', {class: 'hint'}, 'Not found in your repositories')]);
  } catch (error) {
    body.replaceChildren(el('p', {class: 'hint'}, error.message));
  }
}

/** Make the hashes in a text explain their commit on a click. `project` is the Git project it was probably about. */
export const withCommits = (text, project = '') => text.split(HASH).map((part, index) => index % 2
  ? el('button', {type: 'button', class: 'commit', title: 'Show this commit', 'aria-haspopup': 'dialog',
    onclick: event => showCommit(event.currentTarget, part, project)}, part) : part);
