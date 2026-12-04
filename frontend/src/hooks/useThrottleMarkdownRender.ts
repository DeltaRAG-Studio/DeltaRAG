import { useEffect, useRef, useState } from "react";

/** Maximum throttle interval during high-speed streaming (adapted from deepseek-ai/chat-demo). */
const MAX_WAIT_MS = 180;
/** Multiplier over last render commit time to keep frame rate smooth. */
const TIME_CONSUMING_RATE = 2;

/**
 * Adaptively throttles Markdown re-renders during SSE token streaming based on actual
 * React commit cost. Immediately flushes latest content when streaming stops.
 */
export function useThrottleMarkdownRender(content: string, enable: boolean): string {
  const startRef = useRef(performance.now());
  const updatableAtRef = useRef(0);
  const [output, setOutput] = useState(content);

  useEffect(() => {
    const now = performance.now();
    updatableAtRef.current =
      now + Math.min(MAX_WAIT_MS, (now - startRef.current) * TIME_CONSUMING_RATE);
  }, [output]);

  useEffect(() => {
    if (!enable) {
      return;
    }
    const update = () => {
      startRef.current = performance.now();
      setOutput(content);
    };
    const delay = updatableAtRef.current - performance.now();
    if (delay <= 0) {
      update();
      return;
    }
    const timer = setTimeout(update, delay);
    return () => clearTimeout(timer);
  }, [content, enable]);

  return enable ? output : content;
}
