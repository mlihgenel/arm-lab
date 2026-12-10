"use strict";
// Loaded in <head> without defer, so the chosen theme applies before the first paint.
// "auto" follows the system; "light" and "dark" override it.
const THEME_KEY = "armlab.theme";
const THEMES = ["auto", "light", "dark"];

function storedTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return THEMES.includes(value) ? value : "auto";
  } catch (e) { return "auto"; }
}

function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === "auto") delete root.dataset.theme;
  else root.dataset.theme = theme;
  try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* private mode */ }
}

applyTheme(storedTheme());
