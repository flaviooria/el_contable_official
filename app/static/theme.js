// Loaded in <head> (blocking, tiny) so the theme is set before the first paint: no light flash.
// Same key as Basecoat's theme API (window.basecoat.theme), which the switcher button uses.
// Until the viewer picks one, it follows the operating system.
"use strict";

(() => {
  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
  const stored = () => {
    try {
      return localStorage.getItem("themeMode");
    } catch {
      return null; // storage blocked (private mode): just follow the system
    }
  };
  const apply = () => {
    const mode = stored();
    document.documentElement.classList.toggle("dark", mode ? mode === "dark" : darkQuery.matches);
  };
  apply();
  darkQuery.addEventListener("change", () => {
    if (!stored()) {
      apply();
      document.dispatchEvent(new CustomEvent("basecoat:themechange")); // charts repaint like on a toggle
    }
  });
})();
