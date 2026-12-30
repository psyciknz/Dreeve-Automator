"use strict";

(async function () {
  const LABELS = {
    distance: "Distance",
    moving_time: "Moving Time",
    elapsed_time: "Elapsed Time",
    pace: "Pace",
    start_time: "Start Time",
    date: "Date",
    elevation: "Elevation",
    elevation_per_km: "Elevation per Kilometre",
    cadence: "Cadence",
    weather: "Weather Ranges",
    weather_temperature: "Temperature",
    weather_wind_speed: "Wind Speed",
    counters: "Counters",
  };
  const HINTS = {
    distance: "Ranges use kilometres. Leave both bounds blank for a fallback; a blank maximum means no upper limit.",
    moving_time: "Ranges use whole seconds of moving time. Leave both bounds blank for a fallback.",
    elapsed_time: "Ranges use whole seconds of elapsed time. Leave both bounds blank for a fallback.",
    pace: "Ranges use seconds per kilometre. Leave both bounds blank for a fallback.",
    start_time: "Use 24-hour time. Ranges may wrap past midnight; leave both times blank for a fallback.",
    date: "Use YYYY-MM-DD or wildcards such as *-12-25. Leave the date blank for a fallback.",
    elevation: "Ranges use metres climbed. Leave both bounds blank for a fallback.",
    elevation_per_km: "Ranges use metres climbed per kilometre. Leave both bounds blank for a fallback.",
    cadence: "Ranges use steps per minute. Leave both bounds blank for a fallback.",
    weather: "Set temperature and wind-speed ranges. Use {weather.temperature} or {weather.wind_speed} for the matching title or description; when a description is blank, the title is used.",
    counters: "Counter names accept letters, numbers, underscores, and hyphens. The base value increments before use; existing values in counters.json take precedence.",
  };
  const EXAMPLES = {
    distance: { category: [[0, 5, "Short", "Under 5k"], [5, null, "Long", "5k+"]] },
    moving_time: { length: [[0, 1800, "Quick"], [1800, null, "Long"]] },
    elapsed_time: { length: [[0, 3600, "Under an hour"], [3600, null, "Over an hour"]] },
    pace: { intensity: [[360, 600, "Easy"], [300, 360, "Steady"], [null, null, "Run"]] },
    start_time: { time_of_day: [["0500", "1200", "Morning"], ["1200", "1700", "Afternoon"], ["1700", "2300", "Evening"], [null, null, "Night"]] },
    date: { dates: [["*-12-25", "Christmas", "Merry Christmas!"], [null, ""]] },
    elevation: { climb: [[0, 100, "Flat"], [100, null, "Hilly"]] },
    elevation_per_km: { hilliness: [[0, 10, "Flat"], [10, null, "Hilly"]] },
    cadence: { rhythm: [[0, 160, "Relaxed"], [160, null, "Quick feet"]] },
    counters: { "parkrun-total": 99, "parkrun-city1": 0, "parkrun-city2": 10 },
  };
  const NUMBER_UNITS = {
    distance: "km",
    moving_time: "sec",
    elapsed_time: "sec",
    pace: "sec/km",
    elevation: "m",
    elevation_per_km: "m/km",
    cadence: "steps/min",
    weather_temperature: "°C",
    weather_wind_speed: "mph",
  };
  const INTEGER_METRICS = new Set(["moving_time", "elapsed_time"]);
  const NEGATIVE_METRICS = new Set(["weather_temperature"]);
  const WEATHER_EXAMPLE = {
    temperature: [[-100, 8, "Cold"], [8, 18, "Cool"], [18, 25, "Warm"], [25, null, "Hot"]],
    wind_speed: [[0, 10, "Calm"], [10, 25, "Breezy"], [25, null, "Windy"]],
  };

  const root = $("#markers");
  let markers = {};

  async function saveMarker(metric, value, err, onSaved) {
    showError(err, "");
    try {
      let res;
      try {
        res = await api("PUT", `/api/markers/${metric}`, { value });
      } catch (e) {
        if (e.status !== 422 || !e.data || e.data.can_force !== true) throw e;
        if (!confirm(`This marker change will leave part of the config invalid:\n\n${e.message}\n\nSave the marker anyway? You can fix affected templates afterward.`)) {
          showError(err, e.message);
          return;
        }
        res = await api("PUT", `/api/markers/${metric}`, { value, force: true });
      }
      markers = res.markers;
      onSaved(markers[metric]);
      toast(`Saved ${LABELS[metric]}`);
    } catch (e) { showError(err, e.message); }
  }

  function titleOptions(value, label) {
    const isArray = Array.isArray(value);
    const wasNull = value === null;
    const initial = isArray ? value : [value ?? ""];
    const inputs = [];
    const removeButtons = [];
    const rows = el("div", { class: "marker-text-options" });

    function updateRemoveButtons() {
      removeButtons.forEach(button => { button.hidden = inputs.length < 2; });
    }

    function addOption(text = "") {
      const input = el("input", { type: "text", "aria-label": label });
      input.value = text ?? "";
      const removeButton = el("button", {
        type: "button", class: "icon", title: `Remove ${label.toLowerCase()} alternative`,
        onclick: () => {
          if (inputs.length > 1) {
            inputs.splice(inputs.indexOf(input), 1);
            removeButtons.splice(removeButtons.indexOf(removeButton), 1);
            row.remove();
            updateRemoveButtons();
          }
        },
      }, "✕");
      const row = el("div", { class: "marker-text-option" },
        input, removeButton);
      inputs.push(input);
      removeButtons.push(removeButton);
      rows.append(row);
      updateRemoveButtons();
    }

    (initial.length ? initial : [""]).forEach(addOption);
    const addButton = el("button", {
      type: "button", class: "link",
      onclick: () => addOption(),
    }, "+ alternative");

    return {
      element: el("div", { class: "marker-text-editor" }, rows, addButton),
      get() {
        const values = inputs.map(input => input.value);
        if (isArray || values.length > 1) return values;
        if (wasNull && values[0] === "") return null;
        return values[0];
      },
      isPresent(originallyPresent) {
        return originallyPresent || inputs.length > 1 || inputs.some(input => input.value !== "");
      },
    };
  }

  function tableHeaders(metric) {
    if (metric === "date") {
      return ["#", "Date pattern", "Title", "Description (optional)", ""];
    }
    if (metric === "start_time") {
      return ["#", "From", "To", "Title", "Description (optional)", ""];
    }
    const unit = NUMBER_UNITS[metric];
    return ["#", `Min (${unit})`, `Max (${unit})`, "Title", "Description (optional)", ""];
  }

  function toTimeInput(value) {
    return typeof value === "string" && /^\d{4}$/.test(value)
      ? `${value.slice(0, 2)}:${value.slice(2)}` : "";
  }

  function makeRangeRow(metric, category, renumber) {
    category = Array.isArray(category) ? category : [];
    const kind = metric === "date" ? "date" : metric === "start_time" ? "time" : "number";
    const inputs = [];

    if (kind === "date") {
      const date = el("input", {
        type: "text", placeholder: "YYYY-MM-DD or *-12-25",
        "aria-label": "Date pattern",
      });
      date.value = category[0] ?? "";
      inputs.push(date);
    } else if (kind === "time") {
      const from = el("input", { type: "time", "aria-label": "Start time" });
      const to = el("input", { type: "time", "aria-label": "End time" });
      from.value = toTimeInput(category[0]);
      to.value = toTimeInput(category[1]);
      inputs.push(from, to);
    } else {
      const step = INTEGER_METRICS.has(metric) ? "1" : "any";
      const minAttributes = {
        type: "number", step, placeholder: "Min",
        "aria-label": `Minimum ${LABELS[metric].toLowerCase()}`,
      };
      const maxAttributes = {
        type: "number", step, placeholder: "No maximum",
        "aria-label": `Maximum ${LABELS[metric].toLowerCase()}`,
      };
      if (!NEGATIVE_METRICS.has(metric)) {
        minAttributes.min = "0";
        maxAttributes.min = "0";
      }
      const min = el("input", minAttributes);
      const max = el("input", maxAttributes);
      min.value = category[0] ?? "";
      max.value = category[1] ?? "";
      inputs.push(min, max);
    }

    const titleIndex = kind === "date" ? 1 : 2;
    const descriptionIndex = kind === "date" ? 2 : 3;
    const title = titleOptions(category[titleIndex], "Title");
    const description = titleOptions(category[descriptionIndex], "Description (optional)");
    const hadDescription = category.length > descriptionIndex;

    const row = el("tr", {},
      el("td", {}, ""),
      ...inputs.map(input => el("td", {}, input)),
      el("td", {}, title.element),
      el("td", {}, description.element),
      el("td", {}, el("button", {
        type: "button", class: "icon danger", title: `Delete ${LABELS[metric].toLowerCase()} range`,
        onclick: () => { row.remove(); renumber(); },
      }, "✕")));

    row._collect = () => {
      let values;
      if (kind === "date") {
        values = [inputs[0].value.trim() || null, title.get()];
      } else if (kind === "time") {
        const from = inputs[0].value ? inputs[0].value.replace(":", "") : null;
        const to = inputs[1].value ? inputs[1].value.replace(":", "") : null;
        if ((from === null) !== (to === null)) {
          throw new Error("Enter both times, or leave both blank for a fallback.");
        }
        if (from !== null && from === to) {
          throw new Error("Start and end times must not be equal.");
        }
        values = [from, to, title.get()];
      } else {
        const minText = inputs[0].value.trim();
        const maxText = inputs[1].value.trim();
        if (minText === "" && maxText !== "") {
          throw new Error(`A maximum ${LABELS[metric].toLowerCase()} requires a minimum.`);
        }
        const min = minText === "" ? null : Number(minText);
        const max = maxText === "" ? null : Number(maxText);
        if (min !== null && (!Number.isFinite(min) ||
            (!NEGATIVE_METRICS.has(metric) && min < 0))) {
          const requirement = NEGATIVE_METRICS.has(metric)
            ? "a number" : "a non-negative number";
          throw new Error(`Minimum ${LABELS[metric].toLowerCase()} must be ${requirement}.`);
        }
        if (max !== null && (!Number.isFinite(max) ||
            (!NEGATIVE_METRICS.has(metric) && max < 0))) {
          const requirement = NEGATIVE_METRICS.has(metric)
            ? "a number" : "a non-negative number";
          throw new Error(`Maximum ${LABELS[metric].toLowerCase()} must be ${requirement}.`);
        }
        if (INTEGER_METRICS.has(metric) &&
            ((min !== null && !Number.isInteger(min)) || (max !== null && !Number.isInteger(max)))) {
          throw new Error(`${LABELS[metric]} ranges must use whole seconds.`);
        }
        if (min !== null && max !== null && max <= min) {
          throw new Error(`Maximum ${LABELS[metric].toLowerCase()} must be greater than minimum.`);
        }
        values = [min, max, title.get()];
      }
      if (description.isPresent(hadDescription)) values.push(description.get());
      return values;
    };
    return row;
  }

  function rangeTable(metric, categories = []) {
    const body = el("tbody", {});

    function renumber() {
      [...body.children].forEach((row, index) => {
        row.firstElementChild.textContent = String(index + 1);
      });
    }

    function addRange(category = []) {
      body.append(makeRangeRow(metric, category, renumber));
      renumber();
    }

    function replace(items) {
      body.replaceChildren(...items.map(category => makeRangeRow(metric, category, renumber)));
      renumber();
    }

    const table = el("table", { class: "points marker-table" },
      el("thead", {}, el("tr", {},
        ...tableHeaders(metric).map(header => el("th", { scope: "col" }, header)))),
      body);
    replace(categories);
    return {
      element: table,
      addRange,
      replace,
      collect: () => [...body.children].map(row => row._collect()),
    };
  }

  function makeSet(metric, name, categories) {
    const nameInput = el("input", { type: "text", class: "marker-set-name" });
    nameInput.value = name;
    const table = rangeTable(metric, categories);
    const set = el("fieldset", { class: "marker-set" },
      el("legend", {}, `${LABELS[metric]} marker set`),
      el("div", { class: "marker-set-head" },
        el("label", { class: "field" },
          el("span", { class: "label" }, "Marker name"),
          nameInput),
        el("button", {
          type: "button", class: "danger", title: `Delete ${LABELS[metric].toLowerCase()} marker`,
          onclick: () => set.remove(),
        }, "Delete marker")),
      el("div", { class: "marker-table-wrap" }, table.element),
      el("button", {
        type: "button", class: "link",
        onclick: () => table.addRange(),
      }, "+ Add range"));
    set._collect = () => ({
      name: nameInput.value.trim(),
      ranges: table.collect(),
    });
    return set;
  }

  async function persist(metric, value, err, render) {
    await saveMarker(metric, value, err, saved => render(saved ?? {}));
  }

  function namedMarkerCard(metric) {
    const err = el("div", { class: "form-error", hidden: true });
    const sets = el("div", { class: "marker-sets" });
    const addSetButton = el("button", {
      type: "button", class: "link",
      onclick: () => sets.append(makeSet(metric, "", [])),
    }, `+ Add ${LABELS[metric].toLowerCase()} marker`);
    const saveButton = el("button", {
      type: "button", class: "primary",
      onclick: () => {
        const value = {};
        try {
          for (const set of sets.querySelectorAll(".marker-set")) {
            const item = set._collect();
            if (!item.name) throw new Error("Enter a name for each marker set.");
            if (!item.ranges.length) {
              throw new Error(`Add at least one range to each ${LABELS[metric].toLowerCase()} marker set.`);
            }
            if (Object.prototype.hasOwnProperty.call(value, item.name)) {
              throw new Error(`The marker name "${item.name}" is duplicated.`);
            }
            value[item.name] = item.ranges;
          }
        } catch (e) { showError(err, e.message); return; }
        persist(metric, Object.keys(value).length ? value : null, err, render);
      },
    }, "Save");

    function render(value) {
      if (value == null) value = {};
      if (typeof value !== "object" || Array.isArray(value)) {
        throw new Error(`${LABELS[metric]} markers must be an object.`);
      }
      const entries = Object.entries(value);
      if (entries.some(([, categories]) => !Array.isArray(categories))) {
        throw new Error(`${LABELS[metric]} marker ranges must be arrays.`);
      }
      sets.replaceChildren(...entries.map(([name, categories]) =>
        makeSet(metric, name, categories)));
    }

    function refresh(value) {
      try {
        render(value);
        showError(err, "");
        addSetButton.disabled = false;
        saveButton.disabled = false;
      } catch (e) {
        showError(err, e.message);
        addSetButton.disabled = true;
        saveButton.disabled = true;
      }
    }

    const exampleButton = el("button", {
      type: "button", onclick: () => refresh(EXAMPLES[metric]),
    }, "Insert example");
    const revertButton = el("button", {
      type: "button", onclick: () => refresh(markers[metric] ?? {}),
    }, "Revert");
    refresh(markers[metric] ?? {});

    return el("section", { class: "card" },
      el("h2", {}, LABELS[metric]),
      el("p", { class: "muted" }, HINTS[metric]),
      sets, addSetButton, err,
      el("div", { class: "actions" }, saveButton, exampleButton, revertButton));
  }

  function countersCard() {
    const metric = "counters";
    const err = el("div", { class: "form-error", hidden: true });
    const body = el("tbody", {});

    function addCounter(name = "", base = 0) {
      const nameInput = el("input", { type: "text", "aria-label": "Counter name" });
      const baseInput = el("input", {
        type: "number", step: "1", "aria-label": "Counter base value",
      });
      nameInput.value = name;
      baseInput.value = base ?? "";
      const row = el("tr", {},
        el("td", {}, ""),
        el("td", {}, nameInput),
        el("td", {}, baseInput),
        el("td", {}, el("button", {
          type: "button", class: "icon danger", title: "Delete counter",
          onclick: () => { row.remove(); renumber(); },
        }, "✕")));
      row._collect = () => {
        const key = nameInput.value.trim();
        const value = baseInput.value.trim();
        if (!key) throw new Error("Enter a name for each counter.");
        if (value === "" || !Number.isInteger(Number(value))) {
          throw new Error(`Counter "${key}" must have a whole-number base value.`);
        }
        return [key, Number(value)];
      };
      return row;
    }

    function renumber() {
      [...body.children].forEach((row, index) => {
        row.firstElementChild.textContent = String(index + 1);
      });
    }

    function render(value) {
      if (value == null) value = {};
      if (Array.isArray(value)) {
        value = Object.fromEntries(value.map(name => [name, 0]));
      }
      if (typeof value !== "object") {
        throw new Error("Counters must be an object of names and base values.");
      }
      body.replaceChildren(...Object.entries(value).map(([name, base]) =>
        addCounter(name, base)));
      renumber();
    }

    function refresh(value) {
      try {
        render(value);
        showError(err, "");
        addButton.disabled = false;
        saveButton.disabled = false;
      } catch (e) {
        showError(err, e.message);
        addButton.disabled = true;
        saveButton.disabled = true;
      }
    }

    const addButton = el("button", {
      type: "button", class: "link",
      onclick: () => { body.append(addCounter()); renumber(); },
    }, "+ Add counter");
    const saveButton = el("button", {
      type: "button", class: "primary",
      onclick: () => {
        const value = {};
        try {
          for (const row of body.children) {
            const [name, base] = row._collect();
            if (Object.prototype.hasOwnProperty.call(value, name)) {
              throw new Error(`The counter name "${name}" is duplicated.`);
            }
            value[name] = base;
          }
        } catch (e) { showError(err, e.message); return; }
        persist(metric, Object.keys(value).length ? value : null, err, render);
      },
    }, "Save");
    const exampleButton = el("button", {
      type: "button", onclick: () => refresh(EXAMPLES.counters),
    }, "Insert example");
    const revertButton = el("button", {
      type: "button", onclick: () => refresh(markers.counters ?? {}),
    }, "Revert");
    refresh(markers.counters ?? {});

    return el("section", { class: "card" },
      el("h2", {}, LABELS.counters),
      el("p", { class: "muted" }, HINTS.counters),
      el("div", { class: "marker-table-wrap" },
        el("table", { class: "points marker-table counters-table" },
          el("thead", {}, el("tr", {},
            el("th", { scope: "col" }, "#"),
            el("th", { scope: "col" }, "Counter name"),
            el("th", { scope: "col" }, "Base value"),
            el("th", { scope: "col" }, ""))),
          body)),
      addButton, err,
      el("div", { class: "actions" }, saveButton, exampleButton, revertButton));
  }

  function weatherCard() {
    const metric = "weather";
    const err = el("div", { class: "form-error", hidden: true });
    const temperature = rangeTable("weather_temperature");
    const windSpeed = rangeTable("weather_wind_speed");

    function render(value) {
      if (value == null) value = {};
      if (typeof value !== "object" || Array.isArray(value)) {
        throw new Error("Weather markers must be an object.");
      }
      const unknown = Object.keys(value).filter(
        key => !["temperature", "wind_speed"].includes(key));
      if (unknown.length) {
        throw new Error(`Unknown weather marker: ${unknown.join(", ")}.`);
      }
      const temperatures = value.temperature ?? [];
      const winds = value.wind_speed ?? [];
      if (!Array.isArray(temperatures) || !Array.isArray(winds)) {
        throw new Error("Weather marker ranges must be arrays.");
      }
      temperature.replace(temperatures);
      windSpeed.replace(winds);
    }

    function refresh(value) {
      try {
        render(value);
        showError(err, "");
        saveButton.disabled = false;
      } catch (e) {
        showError(err, e.message);
        saveButton.disabled = true;
      }
    }

    const saveButton = el("button", {
      type: "button", class: "primary",
      onclick: () => {
        const value = {};
        const temperatureRanges = temperature.collect();
        const windRanges = windSpeed.collect();
        if (temperatureRanges.length) value.temperature = temperatureRanges;
        if (windRanges.length) value.wind_speed = windRanges;
        persist(metric, Object.keys(value).length ? value : null, err, render);
      },
    }, "Save");
    const exampleButton = el("button", {
      type: "button", onclick: () => refresh(WEATHER_EXAMPLE),
    }, "Insert example");
    const revertButton = el("button", {
      type: "button", onclick: () => refresh(markers[metric] ?? {}),
    }, "Revert");
    refresh(markers[metric] ?? {});

    return el("section", { class: "card" },
      el("h2", {}, LABELS[metric]),
      el("p", { class: "muted" }, HINTS[metric]),
      el("h3", {}, "Temperature ranges (°C)"),
      el("div", { class: "marker-table-wrap" }, temperature.element),
      el("button", {
        type: "button", class: "link",
        onclick: () => temperature.addRange(),
      }, "+ Add temperature range"),
      el("h3", {}, "Wind speed ranges (mph)"),
      el("div", { class: "marker-table-wrap" }, windSpeed.element),
      el("button", {
        type: "button", class: "link",
        onclick: () => windSpeed.addRange(),
      }, "+ Add wind speed range"),
      err,
      el("div", { class: "actions" }, saveButton, exampleButton, revertButton));
  }

  function card(metric) {
    if (metric === "counters") return countersCard();
    if (metric === "weather") return weatherCard();
    return namedMarkerCard(metric);
  }

  try {
    const res = await api("GET", "/api/markers");
    markers = res.markers;
    root.replaceChildren(...res.metrics.map(card));
  } catch (e) {
    root.replaceChildren(el("div", { class: "form-error" }, e.message));
  }
})();
