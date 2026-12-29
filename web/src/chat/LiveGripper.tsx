import { useEffect, useRef } from "react";
import { GRIPPER_PARTS } from "../shell/Logo";
import css from "./Window.module.css";

interface Props {
  size?: number;
  mode: "idle" | "busy" | "waiting";
  reducedMotion: boolean;
}

/** The gripper A from the logo, brought to life in the bubble without duplicating its paths. */
export function LiveGripper({ size = 48, mode, reducedMotion }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const eyeRef = useRef<SVGGElement>(null);

  useEffect(() => {
    const eye = eyeRef.current;
    if (!eye) return;
    if (mode === "busy") { eye.style.transform = reducedMotion ? "" : "translate(0px, 3px)"; return; }
    if (mode === "waiting") { eye.style.transform = reducedMotion ? "" : "translate(0px, -3px)"; return; }
    eye.style.transform = "";
    if (reducedMotion) return;

    let lastX = 0;
    let lastY = 0;
    let raf = 0;
    let px = 0;
    let py = 0;
    const apply = () => {
      raf = 0;
      const box = svgRef.current?.getBoundingClientRect();
      if (!box) return;
      const clamp = (v: number) => Math.round(Math.max(-3, Math.min(3, v / 90)));
      const ex = clamp(px - (box.left + box.width / 2));
      const ey = clamp(py - (box.top + box.height / 2));
      if (ex !== lastX || ey !== lastY) {
        lastX = ex;
        lastY = ey;
        eye.style.transform = `translate(${ex}px, ${ey}px)`;
      }
    };
    const move = (event: PointerEvent) => {
      px = event.clientX;
      py = event.clientY;
      if (!raf) raf = requestAnimationFrame(apply);
    };
    window.addEventListener("pointermove", move, { passive: true });
    return () => {
      window.removeEventListener("pointermove", move);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [mode, reducedMotion]);

  const jawClass = `${css.vb} ${css.jaw} ${mode === "busy" ? css.jawGo : mode === "waiting" ? css.jawOpen : ""}`.trim();
  const cubeClass = `${css.vb} ${mode === "busy" ? css.cubeGo : ""}`.trim();
  return (
    <svg ref={svgRef} viewBox="42 102 112 112" width={size} height={size} aria-hidden="true" className={css.svg}>
      <path fill="currentColor" d={GRIPPER_PARTS.body} />
      <path fill="var(--accent)" d={GRIPPER_PARTS.servo} />
      <g className={cubeClass}><path fill="var(--accent)" d={GRIPPER_PARTS.cube} /></g>
      <g className={jawClass}><path fill="currentColor" d={GRIPPER_PARTS.jaw} /></g>
      <g ref={eyeRef} className={css.vb}><circle className={`${css.vb} ${css.eye}`} cx="113.5" cy="133" r="7.5" fill="var(--raised)" /></g>
    </svg>
  );
}
