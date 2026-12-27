import { NumberField } from "../../ui";
import type { SceneFile } from "./catalog";
import { edits } from "./useDraft";

const cm = (metres: number) => Math.round(metres * 1e4) / 100;
const metres = (centimetres: number) => Math.round(centimetres * 100) / 1e4;

interface LengthProps { label: string; value: number; from: number; to: number; tag: string; set: (scene: SceneFile, metres: number) => SceneFile }
/** A length in centimetres. What is out of range is not taken over. */
export const Length = ({ label, value, from, to, tag, set }: LengthProps) => (
  <NumberField label={label} unit="cm" step={0.1} value={cm(value)} min={cm(from)} max={cm(to)}
    onChange={(next) => { if (next !== null && next !== cm(value)) edits.change((scene) => set(scene, metres(next)), tag); }} />
);
