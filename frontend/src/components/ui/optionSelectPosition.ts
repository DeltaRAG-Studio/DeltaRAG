export interface MenuPosition {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
  openUp: boolean;
  dialog: HTMLElement | null;
}

export function menuPosition(trigger: HTMLElement): MenuPosition {
  const rect = trigger.getBoundingClientRect();
  const dialog = trigger.closest<HTMLElement>('[role="dialog"]');
  const boundary = dialog?.getBoundingClientRect();
  const margin = 8;
  const minX = (boundary?.left ?? 0) + margin;
  const maxX = (boundary?.right ?? window.innerWidth) - margin;
  const minY = (boundary?.top ?? 0) + margin;
  const maxY = (boundary?.bottom ?? window.innerHeight) - margin;
  const width = Math.min(Math.max(rect.width, 240), maxX - minX);
  const left = Math.min(Math.max(rect.left, minX), maxX - width);
  const below = maxY - rect.bottom;
  const above = rect.top - minY;
  const gap = 4;
  const openUp = below < 220 && above > below;
  const maxHeight = Math.max(80, Math.min(320, (openUp ? above : below) - gap));
  const anchorY = openUp ? rect.top - gap : rect.bottom + gap;
  return {
    top: anchorY - (boundary?.top ?? 0) + (dialog ? dialog.scrollTop - dialog.clientTop : 0),
    left: left - (boundary?.left ?? 0) + (dialog ? dialog.scrollLeft - dialog.clientLeft : 0),
    width,
    maxHeight,
    openUp,
    dialog,
  };
}
