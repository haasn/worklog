// Fixed order; chosen to be told apart with color vision deficiencies.
export const palette = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];

/** Show a stored color, adapted to dark mode if it is one of ours. */
export function shade(color) {
  const index = palette.indexOf(color);
  return index < 0 ? color ?? 'var(--several)' : `var(--shade-${index + 1})`;
}
