// Only JS of the app: lives here (not inline) so the CSP can stay at script-src 'self'.
"use strict";

// Destructive forms ask first; the server does not depend on it (it is only a safety net for misclicks).
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

document.querySelectorAll("[data-theme-select]").forEach((select) => {
  select.value = window.theme.current();
  select.addEventListener("change", () => window.theme.set(select.value));
});

// Category picker: Tom Select (search + "Añadir «…»" for new ones), saved in the background without
// reloading, so the page keeps its scroll. Any failure falls back to a normal submit: no change is lost.
const saveStatus = document.getElementById("save-status");
const MAX_CATEGORY_LENGTH = 40;
const cleanCategory = (text) => text.replace(/\s+/g, " ").trim();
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

// Shows a saved category in the given rows (silently: no new save) and offers it in every picker.
const showCategory = (category, ids) => {
  document.querySelectorAll("select[data-category-select]").forEach((other) => {
    other.tomselect?.addOption({ value: category, text: category });
  });
  ids.forEach((id) => {
    const other = document.querySelector(`form[data-transaction-id="${id}"] select[data-category-select]`);
    if (!other) return; // on another page: already saved on the server
    if (other.tomselect) {
      if (other.tomselect.getValue() !== category) other.tomselect.setValue(category, true);
      flash(other.tomselect.wrapper, "is-valid");
    } else {
      other.value = category;
      flash(other, "is-valid");
    }
  });
};

// After changing one movement, offer to apply the category to the others with the same concept.
const offerApplyToSimilar = (form, { concept, similar_count: count }) => {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn btn-link btn-sm p-0 mt-1 text-start";
  button.dataset.applySimilar = "";
  button.textContent = `Aplicar también a los otros ${count} de «${concept}»`; // textContent: no HTML injection
  button.addEventListener("click", async () => {
    button.disabled = true;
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
    }
  });
  form.after(button);
};

document.querySelectorAll("form[data-category-form]").forEach((form) => {
  const select = form.querySelector("select[data-category-select]");
  if (window.TomSelect) {
    const picker = new TomSelect(select, {
      create: (input) => ({ value: cleanCategory(input), text: cleanCategory(input) }),
      createFilter: (input) => cleanCategory(input).length > 0 && cleanCategory(input).length <= MAX_CATEGORY_LENGTH,
      maxOptions: null,
      dropdownParent: "body", // the table scrolls sideways on phones and would clip the list
      render: {
        option_create: (data, escape) => `<div class="create">➕ Añadir <strong>${escape(data.input)}</strong></div>`,
        no_results: () => '<div class="no-results">Sin coincidencias</div>',
      },
      onChange: () => form.requestSubmit(),
      onDropdownClose() {
        this.wrapper.classList.remove("is-typing");
      },
    });
    // While typing, hide the current category (see app.css) so only the typed text shows.
    picker.control_input.addEventListener("input", () => {
      picker.wrapper.classList.toggle("is-typing", picker.control_input.value.length > 0);
    });
  } else {
    select.addEventListener("change", () => form.requestSubmit());
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    form.parentElement.querySelector("[data-apply-similar]")?.remove();
    try {
      const result = await postJson(form.action, new FormData(form));
      showCategory(result.category, result.transaction_ids);
      saveStatus.textContent = `Categoría «${result.category}» guardada en este movimiento.`;
      if (result.similar_count > 0) offerApplyToSimilar(form, result);
    } catch {
      (select.tomselect?.wrapper ?? select).classList.add("is-invalid");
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
    try {
      const result = await postJson(form.action, new FormData(form));
      field.value = result[field.name];
      field.classList.remove("is-invalid");
      form.querySelector("[data-autosave-hint]")?.remove(); // now chosen by hand, no longer "detected"
      flash(field, "is-valid");
      saveStatus.textContent = AUTOSAVE_MESSAGES[field.name](field.value);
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

  // Text, grid and slice borders follow Bootstrap's light/dark variables.
  const applyThemeColors = () => {
    const css = getComputedStyle(document.documentElement);
    Chart.defaults.color = css.getPropertyValue("--bs-body-color").trim();
    Chart.defaults.borderColor = css.getPropertyValue("--bs-border-color").trim();
    charts.forEach((chart) => {
      if (chart.config.type === "doughnut") {
        chart.data.datasets[0].borderColor = css.getPropertyValue("--bs-body-bg").trim();
      }
      chart.update("none");
    });
  };
  applyThemeColors();
  document.addEventListener("themechange", applyThemeColors);

  charts.push(new Chart(document.getElementById("income-expenses-chart"), {
    type: "bar",
    data: {
      labels: data.months,
      datasets: [
        { label: "Ingresos", data: data.income, backgroundColor: "#198754" },
        { label: "Gastos", data: data.expenses, backgroundColor: "#dc3545" },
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
