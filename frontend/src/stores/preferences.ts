import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { Mode } from "../types";

type Preferences = { theme: "light" | "dark" | "system"; sidebar: boolean; sidebarWidth: number; context: boolean; mode: Mode; profile: string; instructions: string; iterations: number | ""; tokens: number | ""; cost: number | ""; seconds: number | "" };
type Store = Preferences & { set: (values: Partial<Preferences>) => void };
export const usePreferences = create<Store>()(persist((set) => ({
  theme: "system", sidebar: true, sidebarWidth: 232, context: true, mode: "standard", profile: "", instructions: "",
  iterations: "", tokens: "", cost: "", seconds: "", set,
}), { name: "research-workbench-ui" }));
