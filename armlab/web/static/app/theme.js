// Loaded in <head> before the first paint. The key is shared with the current panel.
try {
  const theme = localStorage.getItem("armlab.theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
} catch { /* storage unavailable: follow the system */ }
