// Only JS of the app: lives here (not inline) so the CSP can stay at script-src 'self'.
"use strict";

// Destructive forms ask first; the server does not depend on it (it is only a safety net for misclicks).
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

// Saving overlay (Basecoat spinner, centred on the page) while a create/edit/delete is saved, so a slow save
// is not clicked twice. Shown after 300 ms so quick background saves do not flash.
const overlay = document.createElement("div");
overlay.className = "fixed inset-0 z-50 hidden place-items-center bg-background/60";
overlay.setAttribute("role", "status");
overlay.innerHTML =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="size-10 animate-spin text-primary">' +
  '<path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg><span class="sr-only"></span>';
document.body.append(overlay);
let pendingSaves = 0; // a counter, not a flag: two background saves can overlap
const showSaving = () => {
  pendingSaves += 1;
  setTimeout(() => {
    if (!pendingSaves) return;
    overlay.classList.replace("hidden", "grid");
    overlay.lastChild.textContent = "Guardando…";
  }, 300);
};
const hideSaving = () => {
  pendingSaves = Math.max(0, pendingSaves - 1);
  if (pendingSaves) return;
  overlay.classList.replace("grid", "hidden");
  overlay.lastChild.textContent = "";
};

const SUBMIT_BUTTONS = "button:not([type=button]):not([type=reset]), input[type=submit]";
// Full-page saves: listens on document so it runs after the form's own handlers (confirm, background save)
// and skips any submit they cancelled.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (event.defaultPrevented || form.method !== "post") return;
  showSaving();
  // Next tick: disabling now would drop the clicked button's name/value (Apartar/Sacar) from the request.
  // Still needed with the overlay: it blocks clicks, not a second Enter.
  setTimeout(() => form.querySelectorAll(SUBMIT_BUTTONS).forEach((button) => (button.disabled = true)));
});
// Back button (bfcache) restores the page as it was left: undo the busy state.
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  pendingSaves = 1;
  hideSaving();
  document.querySelectorAll(SUBMIT_BUTTONS).forEach((button) => (button.disabled = false));
});

// Basecoat Theme Switcher: its docs use an inline onclick, which the CSP blocks, so it is wired here.
document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
  button.addEventListener("click", () => window.basecoat.theme.toggle());
});

// Category picker (native select; new categories are created in Categorías), saved in the background without
// reloading, so the page keeps its scroll. Any failure falls back to a normal submit: no change is lost.
const saveStatus = document.getElementById("save-status");
const flash = (element, className) => {
  element.classList.add(className);
  setTimeout(() => element.classList.remove(className), 1500);
};

const postJson = async (url, body) => {
  const response = await fetch(url, { method: "POST", body, headers: { Accept: "application/json" } });
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  if (!response.ok || !isJson) throw new Error(`HTTP ${response.status}`);
  return response.json();
};

// Shows a saved category in the given rows (silently: no new save).
const showCategory = (category, ids) => {
  ids.forEach((id) => {
    const other = document.querySelector(`form[data-transaction-id="${id}"] select[data-category-select]`);
    if (!other) return; // on another page: already saved on the server
    other.value = category;
    flash(other, "is-valid");
  });
};

// After changing one movement, offer to apply the category to the others with the same concept.
const offerApplyToSimilar = (form, { concept, similar_count: count }) => {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn mt-1";
  button.dataset.variant = "link";
  button.dataset.size = "xs";
  button.dataset.applySimilar = "";
  button.textContent = `Aplicar también a los otros ${count} de «${concept}»`; // textContent: no HTML injection
  button.addEventListener("click", async () => {
    button.disabled = true;
    showSaving();
    try {
      const applied = await postJson(form.action.replace(/\/category$/, "/apply-similar"), new FormData(form));
      showCategory(applied.category, applied.transaction_ids);
      button.remove();
      saveStatus.textContent =
        `«${applied.category}» aplicada a ${applied.transaction_ids.length} movimientos de «${concept}». ` +
        "Se usará también en las próximas importaciones.";
    } catch {
      button.disabled = false;
      button.textContent = "No se pudo aplicar. Reintentar";
    } finally {
      hideSaving();
    }
  });
  form.after(button);
};

document.querySelectorAll("form[data-category-form]").forEach((form) => {
  const select = form.querySelector("select[data-category-select]");
  select.addEventListener("change", () => form.requestSubmit());

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    form.parentElement.querySelector("[data-apply-similar]")?.remove();
    showSaving();
    try {
      const result = await postJson(form.action, new FormData(form));
      showCategory(result.category, result.transaction_ids);
      saveStatus.textContent = `Categoría «${result.category}» guardada en este movimiento.`;
      if (result.similar_count > 0) offerApplyToSimilar(form, result);
      hideSaving();
    } catch {
      select.classList.add("is-invalid");
      form.submit(); // native submit: skips this handler, regular full-page save
    }
  });
});

// One-field forms (notes, fixed/variable, pot): saved in the background on change (a text field: when it loses
// focus or on Enter). The server answers with the saved value; failures fall back to a full submit.
const AUTOSAVE_MESSAGES = {
  notes: (value) => (value ? "Observaciones guardadas." : "Observaciones borradas."),
  kind: (value) => (value === "fixed" ? "Marcado como gasto fijo." : "Marcado como gasto variable."),
  pot_id: (value) => (value ? "Gasto pagado con la hucha." : "Gasto sin hucha."),
};
document.querySelectorAll("form[data-autosave-form]").forEach((form) => {
  const field = form.querySelector("input:not([type=hidden]), select");
  field.addEventListener("change", () => form.requestSubmit());
  field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || field.tagName !== "INPUT") return;
    event.preventDefault(); // blur fires "change" once; Enter alone would also submit the form a second time
    field.blur();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showSaving();
    try {
      const result = await postJson(form.action, new FormData(form));
      field.value = result[field.name];
      field.classList.remove("is-invalid");
      form.querySelector("[data-autosave-hint]")?.remove(); // now chosen by hand, no longer "detected"
      flash(field, "is-valid");
      saveStatus.textContent = AUTOSAVE_MESSAGES[field.name](field.value);
      hideSaving();
    } catch {
      field.classList.add("is-invalid");
      form.submit();
    }
  });
});

const chartData = document.getElementById("chart-data");
if (chartData && window.Chart) {
  const data = JSON.parse(chartData.textContent);
  const euros = (value) => value.toLocaleString("es-ES", { style: "currency", currency: "EUR" });
  const charts = [];
  const PALETTE = ["#36a2eb", "#ff6384", "#ff9f40", "#ffcd56", "#4bc0c0", "#9966ff", "#c9cbcf", "#2ecc71", "#e67e22", "#8e44ad"];

  // Text, grid, bars and slice borders follow the Basecoat theme tokens (light/dark).
  // Chart.js cannot parse the oklch() the tokens use: paint one pixel and read it back as rgba.
  const pixel = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const token = (name) => {
    pixel.clearRect(0, 0, 1, 1);
    pixel.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    pixel.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = pixel.getImageData(0, 0, 1, 1).data;
    return `rgba(${r}, ${g}, ${b}, ${a / 255})`;
  };
  const applyThemeColors = () => {
    Chart.defaults.color = token("--muted-foreground");
    Chart.defaults.borderColor = token("--border");
    charts.forEach((chart) => {
      if (chart.config.type === "doughnut") {
        chart.data.datasets[0].borderColor = token("--card");
      } else {
        chart.data.datasets[0].backgroundColor = token("--chart-1");
        chart.data.datasets[1].backgroundColor = token("--chart-2");
      }
      chart.update("none");
    });
  };
  applyThemeColors();
  document.addEventListener("basecoat:themechange", applyThemeColors);

  charts.push(new Chart(document.getElementById("income-expenses-chart"), {
    type: "bar",
    data: {
      labels: data.months,
      datasets: [
        { label: "Ingresos", data: data.income, borderRadius: 6, backgroundColor: token("--chart-1") },
        { label: "Gastos", data: data.expenses, borderRadius: 6, backgroundColor: token("--chart-2") },
      ],
    },
    options: { plugins: { tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${euros(ctx.parsed.y)}` } } } },
  }));

  charts.push(new Chart(document.getElementById("categories-chart"), {
    type: "doughnut",
    data: {
      labels: data.categories,
      // Explicit palette: setting a border color (for dark mode) disables Chart.js' automatic colors.
      datasets: [{ data: data.category_totals, backgroundColor: data.categories.map((_, i) => PALETTE[i % PALETTE.length]) }],
    },
    options: {
      plugins: {
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const total = ctx.dataset.data.reduce((sum, value) => sum + value, 0);
              return `${ctx.label}: ${euros(ctx.parsed)} (${((100 * ctx.parsed) / total).toLocaleString("es-ES", { maximumFractionDigits: 1 })} %)`;
            },
          },
        },
      },
    },
  }));
  applyThemeColors();
}
