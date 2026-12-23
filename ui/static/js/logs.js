"use strict";

(async function () {
  const retention = $("#log-retention");
  const errorBox = $("#logs-error");
  const tableWrap = $("#logs-table-wrap");
  const emptyMessage = $("#logs-empty");
  const rows = $("#activity-log-rows");

  try {
    const data = await api("GET", "/api/activity-logs");
    retention.textContent = `Successful changes retained for ${data.retention_days} days.`;
    rows.replaceChildren(...data.entries.map(entry => el("tr", {},
      el("td", {}, entry.date),
      el("td", {}, String(entry.activity_id)),
      el("td", {}, entry.old_title || ""),
      el("td", {}, entry.old_description || ""),
      el("td", {}, entry.new_title || ""),
      el("td", {}, entry.new_description || ""))));
    tableWrap.hidden = data.entries.length === 0;
    emptyMessage.hidden = data.entries.length !== 0;
  } catch (err) {
    showError(errorBox, err.message);
  }
})();
