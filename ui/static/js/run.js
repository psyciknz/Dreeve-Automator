"use strict";

(async function () {
  const activityUrl = $("#activity-url");
  const activityOptions = $("#activity-options");
  const activityListStatus = $("#activity-list-status");
  const errorBox = $("#run-error");
  const batchTestButton = $("#batch-test");
  const batchRunButton = $("#batch-run");
  const batchResult = $("#batch-result");

  function display(value) {
    if (value == null || value === "") return "(empty)";
    return Array.isArray(value) ? value.join(" / ") : String(value);
  }

  function resultView(result) {
    return el("div", { class: "run-result" },
      el("strong", {}, result.applied ? "Activity updated" : "Test preview"),
      el("dl", {},
        el("dt", {}, "Current title"), el("dd", {}, display(result.current.title)),
        el("dt", {}, "Current description"), el("dd", {}, display(result.current.description)),
        el("dt", {}, "New title"), el("dd", {}, result.proposed.title),
        el("dt", {}, "New description"), el("dd", {}, display(result.proposed.description))));
  }

  function batchResultView(result) {
    const summary = el("p", {},
      `${result.scanned_count} new activit${result.scanned_count === 1 ? "y" : "ies"} scanned; ` +
      `${result.eligible_count} eligible; ${result.processed_count} processed.`);
    const rows = result.results.map(item => el("article", { class: "card run-item" },
      el("div", { class: "run-item-head" },
        el("h3", {}, display(item.current && item.current.title)),
        el("span", { class: `badge${item.status === "error" ? " bad" : ""}` }, item.status)),
      el("p", { class: "muted" }, `Activity ${item.activity_id}`),
      item.reason ? el("p", { class: item.status === "error" ? "err" : "muted" }, item.reason) : null,
      item.proposed ? el("dl", {},
        el("dt", {}, "New title"), el("dd", {}, item.proposed.title),
        el("dt", {}, "New description"), el("dd", {}, display(item.proposed.description))) : null));
    return el("div", {}, summary, ...(rows.length ? rows : [
      el("p", { class: "muted" }, "No unseen activities were found."),
    ]));
  }

  async function processBatch(action) {
    showError(errorBox, "");
    if (action === "run" && !confirm(
      "Update every eligible, unseen activity in the latest activity scan? " +
      "This records the scanned activities as seen, like main.py.")) {
      return;
    }

    batchTestButton.disabled = true;
    batchRunButton.disabled = true;
    batchResult.hidden = false;
    batchResult.replaceChildren(el("p", { class: "muted" },
      action === "test" ? "Testing unseen activities…" : "Updating unseen activities…"));
    try {
      const result = await api("POST", "/api/run-all", { action });
      batchResult.replaceChildren(batchResultView(result));
      const failures = result.results.filter(item => item.status === "error").length;
      if (failures) {
        toast(`${failures} activity update(s) failed; see the results below.`, "error");
      } else {
        toast(action === "test" ? "Activity test completed" : "Activity run completed");
      }
    } catch (err) {
      batchResult.replaceChildren(el("div", { class: "form-error" }, err.message));
    } finally {
      batchTestButton.disabled = false;
      batchRunButton.disabled = false;
    }
  }

  async function processTemplate(collection, index, title, action, resultBox) {
    showError(errorBox, "");
    const url = activityUrl.value.trim();
    if (!url) {
      showError(errorBox, "Enter a Dreeve activity URL first.");
      activityUrl.focus();
      return;
    }
    if (action === "run" &&
        !confirm(`Update this activity with "${display(title)}" and the generated description?`)) {
      return;
    }
    resultBox.replaceChildren(el("p", { class: "muted" }, action === "test" ? "Testing…" : "Updating…"));
    resultBox.hidden = false;
    try {
      const result = await api("POST", "/api/run", {
        activity_url: url,
        template_type: collection,
        template_index: index,
        action,
      });
      resultBox.replaceChildren(resultView(result));
      toast(result.applied ? "Activity updated" : "Test completed");
    } catch (err) {
      resultBox.replaceChildren(el("div", { class: "form-error" }, err.message));
    }
  }

  function itemCard(collection, item, index, validationError) {
    const resultBox = el("div", { class: "run-result", hidden: true });
    const disabled = Boolean(validationError);
    const title = display(item.title);
    const buttons = el("div", { class: "actions" },
      el("button", {
        type: "button", disabled,
        onclick: () => processTemplate(collection, index, item.title, "test", resultBox),
      }, "Test"),
      el("button", {
        type: "button", class: "primary", disabled,
        onclick: () => processTemplate(collection, index, item.title, "run", resultBox),
      }, "Run"));
    return el("article", { class: "card run-item" },
      el("div", { class: "run-item-head" },
        el("h3", {}, title),
        el("span", { class: "badge" }, item.priority == null ? "priority: none" : `priority ${item.priority}`)),
      item.description ? el("p", { class: "muted" }, display(item.description)) : null,
      validationError ? el("p", { class: "err" }, "⚠ " + validationError) : null,
      buttons,
      resultBox);
  }

  async function loadCollection(collection, root) {
    const data = await api("GET", `/api/${collection}`);
    const items = data.items.map((item, index) =>
      itemCard(collection, item, index, data.errors[index]));
    root.replaceChildren(...(items.length ? items : [
      el("p", { class: "muted" }, "No templates configured."),
    ]));
  }

  async function loadActivityOptions() {
    try {
      const { activities } = await api("GET", "/api/activities");
      activityOptions.replaceChildren(...activities.map((item) =>
        el("option", { value: item.url, label: item.label })));
      activityListStatus.className = "muted";
      activityListStatus.textContent = activities.length
        ? `${activities.length} activities available.`
        : "Dreeve returned no activities; you can still enter a URL manually.";
    } catch (err) {
      activityListStatus.className = "form-error";
      activityListStatus.textContent =
        `Could not load activities: ${err.message}. You can still enter a URL manually.`;
    }
  }

  batchTestButton.addEventListener("click", () => processBatch("test"));
  batchRunButton.addEventListener("click", () => processBatch("run"));

  loadActivityOptions();
  try {
    await Promise.all([
      loadCollection("route_templates", $("#route-templates")),
      loadCollection("templates", $("#templates")),
    ]);
  } catch (err) {
    showError(errorBox, err.message);
  }
})();
