// Loaded in <head> (blocking, tiny) so the theme is set before the first paint: no light flash.
// "auto" follows the operating system; the viewer's choice lives only in this browser.
"use strict";

(() => {
  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

  const storedChoice = () => {
    try {
      return localStorage.getItem("theme") || "auto";
    } catch {
      return "auto"; // storage blocked (private mode): just follow the system
    }
  };

  const apply = (choice) => {
    const theme = choice === "auto" ? (darkQuery.matches ? "dark" : "light") : choice;
    document.documentElement.setAttribute("data-bs-theme", theme);
    document.dispatchEvent(new Event("themechange"));
  };

  apply(storedChoice());
  darkQuery.addEventListener("change", () => {
    if (storedChoice() === "auto") apply("auto");
  });

  window.theme = {
    current: storedChoice,
    set: (choice) => {
      try {
        localStorage.setItem("theme", choice);
      } catch {
        // not persisted, still applied for this page
      }
      apply(choice);
    },
  };
})();
