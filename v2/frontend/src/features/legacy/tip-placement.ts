// Where a label or panel that hangs from a small trigger opens, so that it stays on screen:
// the content flag (#254) and the phase symbol's name (#727).

// Matches the widths in static/style.css (.content-flag form, .content-flag-thanks, .report-sym::after).
const PANEL_WIDTH = 220;
const EDGE_GAP = 8;
// Narrower than this, the reason picker and the Send button no longer fit.
const MIN_PANEL_WIDTH = 160;

type Bounds = {left: number; right: number};

// The edges the panel must stay inside: the screen, and the inner box of every ancestor
// that clips its overflow (the arguments tab's panel does). At phone width that panel can be
// wider than the screen, so neither alone is enough (#254).
export function clipBounds(from: HTMLElement): Bounds {
  const bounds = {left: 0, right: document.documentElement.clientWidth || window.innerWidth};
  for (let el = from.parentElement; el; el = el.parentElement) {
    if (getComputedStyle(el).overflowX === 'visible') continue;
    const rect = el.getBoundingClientRect();
    // Leave out the borders and a scrollbar: the panel cannot use them.
    bounds.left = Math.max(bounds.left, rect.left + el.clientLeft);
    bounds.right = Math.min(bounds.right, rect.right - (el.offsetWidth - el.clientWidth - el.clientLeft));
  }
  return bounds;
}

export type TipPlacement = {opensRight: boolean; width?: number};

// The panel opens leftward from the trigger. A trigger near the left of its card (an
// argument's flag) would push it past the card's edge, where it is cut off (#254): open
// toward the side with more room, and narrow the panel when neither side has its width.
// Measured on the trigger, so it works in either text direction.
export function placeTip(trigger: Bounds, bounds: Bounds): TipPlacement {
  const roomLeftward = trigger.right - bounds.left;
  const roomRightward = bounds.right - trigger.left;
  if (roomLeftward >= PANEL_WIDTH) return {opensRight: false};
  const opensRight = roomRightward > roomLeftward;
  const room = opensRight ? roomRightward : roomLeftward;
  return room >= PANEL_WIDTH
    ? {opensRight}
    : {opensRight, width: Math.max(room - EDGE_GAP, MIN_PANEL_WIDTH)};
}
