/** Rules for activity which is not work. */
import {patternTable} from './patterns.js';
import {project, state} from './state.js';

/** Save all rules as a single edit. */
export const saveExclusions = patterns => ['config', {changes: [
  {table: ['exclude'], value: Object.keys(patterns).length ? patternTable(patterns) : null, expected: state.report.config.exclude}]}];

/** Warn about activity which would no longer count for a project. */
export function describeLoss({claimed}) {
  if (!claimed.length) return '';
  const parts = claimed.map(({project_id: id, count}) => `${count.toLocaleString()} of ${project(id)?.name ?? id}`);
  return `. This includes ${parts.join(', ')}, which would no longer count.`;
}
