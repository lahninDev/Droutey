import { useEffect, useRef } from "react";

const DURATION_MS = 1600;
const SAMPLES = 24;
const SVG_NS = "http://www.w3.org/2000/svg";

interface FlowPulseProps {
  /** SVG path the pulse follows, in cluster coordinates (same space as the edge overlay). */
  d: string;
  delaySeconds: number;
}

/**
 * One moving dot on a live edge. An HTML element animated with `transform` only (Web Animations API):
 * the compositor runs it, so it costs no main-thread style/layout/paint per frame (T-904). SVG
 * <animateMotion> or CSS offset-path on SVG elements repainted the overlay every frame (~20% of a core).
 * Decorative; FlowEdges omits pulses under reduced motion.
 */
export function FlowPulse({ d, delaySeconds }: FlowPulseProps) {
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const element = ref.current;
    if (element === null || typeof element.animate !== "function") {
      return;
    }
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    if (typeof path.getTotalLength !== "function") {
      return;
    }
    const length = path.getTotalLength();
    const keyframes: Keyframe[] = [];
    for (let i = 0; i <= SAMPLES; i += 1) {
      const point = path.getPointAtLength((length * i) / SAMPLES);
      keyframes.push({ transform: `translate(${point.x}px, ${point.y}px)` });
    }
    const animation = element.animate(keyframes, {
      duration: DURATION_MS,
      delay: delaySeconds * 1000,
      iterations: Infinity,
      easing: "linear",
    });
    return () => animation.cancel();
  }, [d, delaySeconds]);

  return <span ref={ref} className="dr-flow-pulse" data-pulse="" aria-hidden="true" />;
}
