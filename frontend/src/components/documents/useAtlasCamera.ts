import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent, PointerEvent, RefObject } from "react";

const home = { yaw: -0.62, pitch: 0.42, zoom: 1, x: 0, y: 0 };
const presets = {
  iso: home,
  top: { ...home, yaw: 0, pitch: Math.PI / 2 },
  front: { ...home, yaw: 0, pitch: 0 },
};

function rotate(camera: typeof home, dx: number, dy: number, height: number) {
  return {
    ...camera,
    yaw: camera.yaw + (dx / height) * Math.PI * 2,
    pitch: Math.max(-Math.PI / 2, Math.min(Math.PI / 2, camera.pitch + (dy / height) * Math.PI)),
  };
}

function zoomAt(camera: typeof home, factor: number, x = 0, y = 0) {
  const zoom = Math.max(0.35, Math.min(5, camera.zoom * factor));
  const ratio = zoom / camera.zoom;
  return { ...camera, zoom, x: x + (camera.x - x) * ratio, y: y + (camera.y - y) * ratio };
}

type Position = { x: number; y: number };
type Drag = {
  pointers: Map<number, Position>;
  mode: "rotate" | "pan" | "zoom";
  start: Position;
  moved: boolean;
};

function localPosition(target: HTMLCanvasElement, { x, y }: Position): Position {
  const rect = target.getBoundingClientRect();
  return { x: x - rect.left - rect.width / 2, y: y - rect.top - rect.height / 2 };
}

export function useAtlasCamera(
  canvas: RefObject<HTMLCanvasElement | null>,
  clearHover: () => void,
) {
  const [camera, setCamera] = useState(home);
  const nextCamera = useRef(home);
  const frame = useRef<number | null>(null);
  const drag = useRef<Drag | null>(null);

  function update(transform: (value: typeof home) => typeof home) {
    nextCamera.current = transform(nextCamera.current);
    frame.current ??= requestAnimationFrame(() => {
      frame.current = null;
      setCamera(nextCamera.current);
    });
  }

  useEffect(() => {
    const target = canvas.current;
    if (!target) return;
    let pinchScale: number | null = null;

    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      if (pinchScale !== null) return;
      clearHover();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? target.clientHeight : 1;
      const { x, y } = localPosition(target, { x: event.clientX, y: event.clientY });
      if (!event.ctrlKey && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY))) {
        const dx = (event.deltaX || event.deltaY) * unit;
        const dy = event.deltaX && !event.shiftKey ? event.deltaY * unit : 0;
        update((value) => ({ ...value, x: value.x - dx, y: value.y - dy }));
      } else {
        const delta = Math.max(-180, Math.min(180, event.deltaY * unit));
        update((value) => zoomAt(value, Math.exp(-delta * (event.ctrlKey ? 0.009 : 0.0025)), x, y));
      }
    };

    // Safari can dispatch native gesture events for trackpad pinches.
    const safariGesture = (event: Event) => {
      event.preventDefault();
      const { scale, clientX, clientY } = event as MouseEvent & { scale: number };
      if (event.type === "gesturestart") pinchScale = 1;
      if (event.type === "gesturechange" && pinchScale !== null && scale > 0) {
        clearHover();
        const factor = scale / pinchScale;
        const { x, y } = localPosition(target, { x: clientX, y: clientY });
        update((value) => zoomAt(value, factor, x, y));
        pinchScale = scale;
      }
      if (event.type === "gestureend") pinchScale = null;
    };

    target.addEventListener("wheel", wheel, { passive: false });
    const gestures = ["gesturestart", "gesturechange", "gestureend"];
    gestures.forEach((type) => target.addEventListener(type, safariGesture, { passive: false }));
    return () => {
      target.removeEventListener("wheel", wheel);
      gestures.forEach((type) => target.removeEventListener(type, safariGesture));
      if (frame.current !== null) cancelAnimationFrame(frame.current);
      frame.current = null;
    };
  }, [canvas, clearHover]);

  function pointerDown(event: PointerEvent<HTMLCanvasElement>) {
    const { button, clientX: x, clientY: y, pointerId, pointerType } = event;
    if (button > 2 || (drag.current && (pointerType !== "touch" || drag.current.pointers.size >= 2))) return;
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    const pan = button === 2 || event.shiftKey || event.ctrlKey || event.metaKey;
    const mode = button === 1 ? "zoom" : pan ? "pan" : "rotate";
    const position = { x, y };
    drag.current ??= { pointers: new Map(), mode, start: position, moved: false };
    drag.current.pointers.set(pointerId, position);
    if (drag.current.pointers.size === 2) drag.current.moved = true;
    event.currentTarget.setPointerCapture(pointerId);
    clearHover();
  }

  function pointerMove(event: PointerEvent<HTMLCanvasElement>) {
    const state = drag.current;
    if (!state) return false;
    const previous = state.pointers.get(event.pointerId);
    if (!previous) return true;
    const { clientX: x, clientY: y, currentTarget: target } = event;
    if (!state.moved && Math.hypot(x - state.start.x, y - state.start.y) < 4) return true;
    state.moved = true;
    const dx = x - previous.x;
    const dy = y - previous.y;
    state.pointers.set(event.pointerId, { x, y });

    const other = [...state.pointers].find(([id]) => id !== event.pointerId)?.[1];
    if (other) {
      const distance = Math.hypot(previous.x - other.x, previous.y - other.y);
      const factor = distance > 0 ? Math.hypot(x - other.x, y - other.y) / distance : 1;
      const center = localPosition(target, { x: (x + other.x) / 2, y: (y + other.y) / 2 });
      update((value) => {
        const panned = { ...value, x: value.x + dx / 2, y: value.y + dy / 2 };
        return zoomAt(panned, factor, center.x, center.y);
      });
    } else if (state.mode === "pan") {
      update((value) => ({ ...value, x: value.x + dx, y: value.y + dy }));
    } else if (state.mode === "zoom") {
      const anchor = localPosition(target, state.start);
      update((value) => zoomAt(value, Math.exp(dy * 0.008), anchor.x, anchor.y));
    } else {
      update((value) => rotate(value, dx, dy, Math.max(1, target.clientHeight)));
    }
    return true;
  }

  function finishPointer(event: PointerEvent<HTMLCanvasElement>) {
    const state = drag.current;
    if (!state?.pointers.delete(event.pointerId)) return false;
    const click = event.type === "pointerup" && !state.moved && state.mode === "rotate"
      && Math.hypot(event.clientX - state.start.x, event.clientY - state.start.y) < 4;
    if (state.pointers.size === 0) drag.current = null;
    return click;
  }

  function keyDown(event: KeyboardEvent<HTMLCanvasElement>) {
    const offsets: Record<string, Position> = {
      ArrowLeft: { x: -24, y: 0 }, ArrowRight: { x: 24, y: 0 },
      ArrowUp: { x: 0, y: -24 }, ArrowDown: { x: 0, y: 24 },
    };
    const offset = offsets[event.key];
    if (offset) {
      const height = Math.max(1, event.currentTarget.clientHeight);
      update((value) => event.shiftKey
        ? { ...value, x: value.x + offset.x, y: value.y + offset.y }
        : rotate(value, offset.x, offset.y, height));
    } else if (event.key === "+" || event.key === "=" || event.key === "-") {
      update((value) => zoomAt(value, event.key === "-" ? 1 / 1.2 : 1.2));
    } else if (event.key === "Home" || event.key === "0") {
      update(() => home);
    } else {
      return;
    }
    event.preventDefault();
    clearHover();
  }

  return {
    camera,
    preset: (name: keyof typeof presets) => { clearHover(); update(() => presets[name]); },
    zoomBy: (factor: number) => { clearHover(); update((value) => zoomAt(value, factor)); },
    pointerDown,
    pointerMove,
    finishPointer,
    keyDown,
  };
}
