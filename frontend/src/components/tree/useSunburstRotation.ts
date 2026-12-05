import { useRef, useState, type MouseEvent, type PointerEvent } from "react";

const DRAG_THRESHOLD = 5;
const STEP = 30;

function polar(event: PointerEvent<SVGSVGElement>, cx: number, cy: number) {
  const matrix = event.currentTarget.getScreenCTM();
  if (!matrix) return null;
  const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
  const x = point.x - cx;
  const y = point.y - cy;
  return { angle: Math.atan2(y, x) * 180 / Math.PI, radius: Math.hypot(x, y) };
}

export function useSunburstRotation(cx: number, cy: number) {
  const [rotation, setRotation] = useState(0);
  const gesture = useRef<{
    id: number;
    x: number;
    y: number;
    angle: number;
    dragging: boolean;
  } | null>(null);
  const suppressClick = useRef(false);

  const onPointerDown = (event: PointerEvent<SVGSVGElement>) => {
    suppressClick.current = false;
    // Touch uses the step controls so the SVG does not consume page scrolling.
    if (event.button !== 0 || event.pointerType === "touch") return;
    const point = polar(event, cx, cy);
    if (!point || point.radius < 60 || point.radius > 179) return;
    gesture.current = {
      id: event.pointerId, x: event.clientX, y: event.clientY, angle: point.angle, dragging: false,
    };
  };

  const onPointerMove = (event: PointerEvent<SVGSVGElement>) => {
    const current = gesture.current;
    if (!current || current.id !== event.pointerId) return;
    if (!current.dragging) {
      if (Math.hypot(event.clientX - current.x, event.clientY - current.y) < DRAG_THRESHOLD) return;
      current.dragging = true;
      suppressClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
    }
    const point = polar(event, cx, cy);
    if (!point || point.radius < 36) return;
    const delta = ((point.angle - current.angle + 540) % 360) - 180;
    current.angle = point.angle;
    setRotation((previous) => (previous + delta + 360) % 360);
  };

  const finish = (event: PointerEvent<SVGSVGElement>) => {
    if (gesture.current?.id === event.pointerId) gesture.current = null;
  };

  const onClickCapture = (event: MouseEvent<SVGSVGElement>) => {
    if (!suppressClick.current) return;
    suppressClick.current = false;
    event.stopPropagation();
  };

  return {
    rotation,
    rotate: (direction: -1 | 1) => setRotation((angle) => (angle + direction * STEP + 360) % 360),
    reset: () => setRotation(0),
    events: {
      onPointerDown,
      onPointerMove,
      onPointerUp: finish,
      onPointerCancel: finish,
      onPointerLeave: (event: PointerEvent<SVGSVGElement>) => {
        if (!gesture.current?.dragging) finish(event);
      },
      onClickCapture,
    },
  };
}
