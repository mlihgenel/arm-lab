import { create } from "zustand";
import type { Theme } from "./three/look";

/** The look that the 3D view has now. */
export const useDrawnTheme = create<{ theme: Theme }>(() => ({ theme: "light" }));
