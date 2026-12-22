import {api} from './api.js';
import {el, empty} from './dom.js';
import {statuses, taskName} from './report.js';
import {duration, sessionTimes} from './time.js';

export function field(label, control, hint) {
  return el('label', {class: 'field'}, el('span', null, label), control,
    hint && el('small', {class: 'field-hint'}, hint));
}

export function recordKey(record) {
  return record ? {id: record.id, revision: record.revision} : {};
}

function previewContent(before, after, details) {
  const old = before.summary;
  const next = after.summary;
  const signatures = data => {
    const names = new Map(data.records.tasks.map(task => [task.id, task.name]));
    return new Map(data.sessions.map(session => [session.id, JSON.stringify([
      session.start, session.end, session.status, session.task_id, session.actual_seconds,
      session.rounded_seconds, names.get(session.task_id), session.candidates,
    ])]));
  };
  const oldSessions = signatures(before);
  const newSessions = signatures(after);
  const changed = new Set([...oldSessions.keys(), ...newSessions.keys()].filter(id => oldSessions.get(id) !== newSessions.get(id)));
  const oldById = new Map(before.sessions.map(session => [session.id, session]));
  const newById = new Map(after.sessions.map(session => [session.id, session]));
  const label = (state, session) => session ? session.task_id ? taskName(state, session.task_id) : statuses[session.status] : 'Not in report';
  const period = next.period;
  return [
    el('div', {class: 'preview-label'}, el('strong', null, 'Preview only · nothing saved'),
      el('p', null, `Current report filters · ${period.start ?? 'Open start'} → ${period.end_exclusive ?? 'Open end'} · ${period.timezone}`)),
    ...(details ? [details] : []),
    el('div', {class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Preview totals'}, el('table', {class: 'preview-table'},
      el('thead', null, el('tr', null, ['Report totals', 'Current', 'Preview'].map(header => el('th', {scope: 'col'}, header)))),
      el('tbody', null, [
        ['Actual time', duration(old.totals.actual_seconds), duration(next.totals.actual_seconds)],
        ['Rounded time', duration(old.totals.rounded_seconds), duration(next.totals.rounded_seconds)],
        ['Needs review', duration(old.unresolved_seconds), duration(next.unresolved_seconds)],
        ['Excluded time', duration(old.totals.excluded_seconds), duration(next.totals.excluded_seconds)],
        ['Stale decisions', before.stale.length, after.stale.length],
      ].map(([title, previous, proposed]) => el('tr', null, el('th', {scope: 'row'}, title), el('td', {class: 'numeric'}, previous), el('td', {class: 'numeric'}, proposed)))),
    )),
    changed.size ? el('section', {class: 'preview-sessions'}, el('h3', null, `${changed.size} ${changed.size === 1 ? 'session changed' : 'sessions changed'}`),
      el('ul', {class: 'compact-list'}, [...changed].slice(0, 8).map(id => {
        const previous = oldById.get(id);
        const proposed = newById.get(id);
        const session = proposed ?? previous;
        const timezone = proposed ? after.policy.timezone : before.policy.timezone;
        return el('li', null, el('span', null, `${sessionTimes(session, timezone)} · ${duration(session.actual_seconds)}`),
          el('strong', null, `${label(before, previous)} → ${label(after, proposed)}`));
      })), changed.size > 8 ? el('p', {class: 'field-hint'}, `And ${changed.size - 8} more.`) : null,
    ) : empty('No session changes in this report', 'Changes can still affect activity outside the current report filters.'),
  ];
}

export function createEditor(dialog, saved) {
  const title = dialog.querySelector('h2');
  const content = dialog.querySelector('.dialog-content');
  const close = dialog.querySelector('.icon-button');
  let busy = false;
  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });

  return function edit(state, query, {kind, heading, intro, fields = [], build, success, undo, onSaved,
    previewDetails, allowPreview = kind === 'rules' || kind === 'decisions'}) {
    title.textContent = heading;
    const draft = el('fieldset', {class: 'editor-fields'}, fields);
    const preview = el('div', {class: 'preview', hidden: true});
    const error = el('p', {class: 'editor-error', role: 'alert', hidden: true});
    const submit = el('button', {class: 'primary', type: 'submit'}, 'Save changes');
    const inspect = el('button', {type: 'button', hidden: !allowPreview, onclick: () => {
      if (form.reportValidity()) request(true);
    }}, 'Preview changes');
    const back = el('button', {type: 'button', hidden: true, onclick: () => showDraft()}, 'Edit draft');
    const cancel = el('button', {type: 'button', onclick: () => dialog.close()}, 'Cancel');
    const form = el('form', {class: 'editor-form'}, intro && el('p', {class: 'editor-intro'}, intro), draft, preview, error,
      el('div', {class: 'editor-actions'}, back, cancel, inspect, submit));
    let previewedBody;
    function showDraft() {
      preview.hidden = error.hidden = back.hidden = true;
      draft.hidden = draft.disabled = inspect.hidden = false;
      previewedBody = undefined;
      (draft.querySelector('input, select, button') || submit).focus();
    }
    function setBusy(value) {
      busy = value;
      close.disabled = cancel.disabled = submit.disabled = inspect.disabled = back.disabled = value;
      draft.disabled = value || previewedBody !== undefined;
      form.setAttribute('aria-busy', String(value));
    }
    async function request(previewing) {
      if (busy) return;
      error.hidden = true;
      let result;
      try {
        const payload = previewedBody ?? build(new FormData(form));
        const params = new URLSearchParams(query);
        params.set('preview', '1');
        setBusy(true);
        result = await api(`/api/${kind}${previewing ? `?${params}` : ''}`, {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
        });
        if (previewing) {
          preview.replaceChildren(...previewContent(state, result, previewDetails?.(state, result)));
          previewedBody = payload;
          draft.hidden = inspect.hidden = true;
          preview.hidden = back.hidden = false;
        }
      } catch (problem) {
        error.textContent = problem.message;
        error.hidden = false;
        return;
      } finally {
        setBusy(false);
      }
      if (previewing) {
        submit.focus();
      } else {
        dialog.close();
        saved(query, success, undo?.(result));
        onSaved?.(result);
      }
    }
    form.addEventListener('submit', event => { event.preventDefault(); request(false); });
    content.replaceChildren(form);
    content.scrollTop = 0;
    dialog.showModal();
    (draft.querySelector('input, select, button') || submit).focus();
  };
}
