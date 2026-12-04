// Compare and Feedback use one whole star per point.
export const RATING_MIN = 1;
export const RATING_MAX = 4;

export const isRating = (value) => Number.isInteger(value) && value >= RATING_MIN && value <= RATING_MAX;

// Older entries have no scale field. Their values count half stars from 1 to 10.
const legacyStars = [null, 1, 1, 2, 2, 3, 3, 3, 3, 3, 4];
export function ratingStars(value, scale) {
  if (scale === RATING_MAX) return isRating(value) ? value : null;
  if (scale === undefined && Number.isInteger(value)) return legacyStars[value] ?? null;
  return null;
}

export function readRating(entry) {
  if (!entry) return null;
  if (entry.scale !== undefined) return entry;
  return { ...entry, scale: RATING_MAX, value: ratingStars(entry.value, entry.scale) };
}

export function starsLabel(value) {
  return isRating(value) ? `${value} of ${RATING_MAX} stars` : "Not rated";
}

export function starsText(value) {
  return isRating(value) ? "★".repeat(value) : "";
}

/** Arrow keys move one star at a time. No rating starts at the lowest. */
export function stepRating(value, by) {
  return isRating(value) ? Math.min(RATING_MAX, Math.max(RATING_MIN, value + by)) : RATING_MIN;
}
