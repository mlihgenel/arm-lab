import { useEffect } from "react";
import { create } from "zustand";
import { loadRenderer } from "./loadRenderer";

type State = "loading" | "ready" | "none";
const useStore = create<{ state: State }>(() => ({ state: "loading" }));

/** Whether the 3D view can be shown. Asking for it starts loading it. */
export function useRendererState(): State {
  useEffect(() => {
    void loadRenderer().then((renderer) => useStore.setState({ state: renderer ? "ready" : "none" }));
  }, []);
  return useStore(({ state }) => state);
}
