import { useSyncExternalStore } from "react";
import { request } from "./api";

export const THEMES = {
  cover: { name: "Album colours", swatch: "linear-gradient(135deg, #7c3b46, #39404d 55%, #1b1e25)", deck: "#a4a9b2", accent: "#f2b84b" },
  black: { name: "Black", swatch: "radial-gradient(circle at 85% 10%, #7a1820, transparent 60%), #08080a", deck: "#1b1b1e", accent: "#ff6259" },
  graphite: { name: "Dark grey", swatch: "radial-gradient(circle at 15% 85%, #2f5a35, transparent 60%), #222327", deck: "#34363b", accent: "#74dc78" },
  silver: { name: "Grey", swatch: "linear-gradient(145deg, #8f939b, #4a4d54)", deck: "#c3c6cc", accent: "#c4d8ff" },
  blue: { name: "Blue", swatch: "radial-gradient(circle at 80% 90%, #1f7f80, transparent 65%), #14365c", deck: "#23384f", accent: "#78d8e6" },
  brown: { name: "Brown", swatch: "radial-gradient(circle at 85% 15%, #a44d1c, transparent 65%), #24160f", deck: "#6b452c", accent: "#ffa268" },
  white: { name: "White", swatch: "radial-gradient(circle at 85% 85%, #f3cfe6, transparent 60%), linear-gradient(#fbfcff, #d5d8df)", deck: "#eceae4", accent: "#4a4fd0" },
} as const;
export type Theme = keyof typeof THEMES;

export const VINYLS = {
  black: { name: "Black", colour: "#0d0d0f" },
  cream: { name: "Cream", colour: "#ddd6c4" },
  red: { name: "Red", colour: "#a3121d" },
  orange: { name: "Orange", colour: "#d8641a" },
  green: { name: "Green", colour: "#1c6b43" },
  blue: { name: "Blue", colour: "#1b4c9c" },
  violet: { name: "Violet", colour: "#5b2b91" },
  "marble-cover": { name: "Marble (cover)", colour: "cover" },
  "liquid-cover": { name: "Liquid (cover)", colour: "cover" },
  "liquid-theme": { name: "Liquid (theme)", colour: "theme" },
} as const;
export type Vinyl = keyof typeof VINYLS;

interface Look { theme: Theme; vinyl: Vinyl }
const KEY = "look";
let look: Look = { theme: "cover", vinyl: "black" };
const listeners = new Set<() => void>();

function apply(next: Partial<Look>) {
  look = {
    theme: next.theme && next.theme in THEMES ? next.theme : look.theme,
    vinyl: next.vinyl && next.vinyl in VINYLS ? next.vinyl : look.vinyl,
  };
  document.documentElement.dataset.theme = look.theme;
  localStorage.setItem(KEY, JSON.stringify(look));
  listeners.forEach((listener) => listener());
}

// The last look is applied before the first paint. The saved settings follow a moment later.
try { apply(JSON.parse(localStorage.getItem(KEY) ?? "{}")); } catch { apply({}); }

export const restoreLook = (saved: { theme?: string; vinyl?: string }) => apply(saved as Partial<Look>);
export function setLook(change: Partial<Look>) {
  apply(change);
  request("PUT", "/settings", change).catch(() => undefined);
}
export const useLook = () => useSyncExternalStore(
  (listener) => { listeners.add(listener); return () => { listeners.delete(listener); }; }, () => look);
