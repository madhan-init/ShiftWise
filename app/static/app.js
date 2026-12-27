let selectedVersion = "3.3";

function renderCitations(container, citations) {
  container.innerHTML = "";
  (citations || []).forEach((cite) => {
    const span = document.createElement("span");
    span.className = "cite-pill";
    span.textContent = cite;
    container.appendChild(span);
  });
}

async function refreshUsage() {
  const bar = document.getElementById("usage-bar");
  try {
    const res = await fetch("/usage");
    if (!res.ok) return;
    const data = await res.json();
    bar.textContent = `Usage: ${data.total_calls} calls | ${data.total_input_tokens + data.total_output_tokens} tokens | $${Number(data.total_cost_usd).toFixed(5)}`;
  } catch (_err) {
    bar.textContent = "Usage: unavailable";
  }
}

document.querySelectorAll(".ver-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    selectedVersion = btn.dataset.version;
    document.querySelectorAll(".ver-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("locked-ver-label").textContent = selectedVersion;
  });
});

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.tab;
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${target}`).classList.add("active");
  });
});

document.getElementById("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = document.getElementById("ask-input").value.trim();
  if (!question) return;

  const box = document.getElementById("ask-result");
  const answerEl = document.getElementById("ask-answer");
  const metaEl = document.getElementById("ask-meta");
  const citesEl = document.getElementById("ask-citations");

  box.classList.remove("hidden");
  answerEl.textContent = "Querying ShiftWise...";
  citesEl.innerHTML = "";

  const res = await fetch("/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, version: selectedVersion }),
  });
  const data = await res.json();
  if (!res.ok) {
    answerEl.textContent = `Error: ${data.detail || res.statusText}`;
    return;
  }

  metaEl.textContent = `v${data.version || selectedVersion} | ${data.model}`;
  renderCitations(citesEl, data.citations);
  answerEl.textContent = data.answer;
  refreshUsage();
});

function formatChunkList(chunks) {
  if (!chunks || chunks.length === 0) return "(No matching chunks found)";
  return chunks.map((c) => `${c.citation} (${c.heading || "snippet"})\n${c.content}`).join("\n\n");
}

document.getElementById("diff-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const query = document.getElementById("diff-input").value.trim();
  const fromVersion = document.getElementById("diff-from").value;
  const toVersion = document.getElementById("diff-to").value;
  if (!query) return;

  const box = document.getElementById("diff-result");
  const summaryEl = document.getElementById("diff-summary");
  box.classList.remove("hidden");
  summaryEl.textContent = "Comparing versions...";

  const res = await fetch("/diff", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, from_version: fromVersion, to_version: toVersion }),
  });
  const data = await res.json();
  if (!res.ok) {
    summaryEl.textContent = `Error: ${data.detail || res.statusText}`;
    return;
  }

  summaryEl.textContent = data.summary;
  document.getElementById("diff-from-title").textContent = `Spring Boot ${data.from_version}`;
  document.getElementById("diff-to-title").textContent = `Spring Boot ${data.to_version}`;
  renderCitations(document.getElementById("diff-from-cites"), data.from_citations);
  renderCitations(document.getElementById("diff-to-cites"), data.to_citations);
  document.getElementById("diff-from-code").textContent = formatChunkList(data.from_chunks);
  document.getElementById("diff-to-code").textContent = formatChunkList(data.to_chunks);
  refreshUsage();
});

document.getElementById("review-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const diff = document.getElementById("review-diff").value;
  const fromVersion = document.getElementById("review-from").value;
  const toVersion = document.getElementById("review-to").value;
  if (!diff.trim()) return;

  const box = document.getElementById("review-result");
  const statusEl = document.getElementById("review-status");
  const summaryEl = document.getElementById("review-summary");
  const commentsEl = document.getElementById("review-comments");

  box.classList.remove("hidden");
  summaryEl.textContent = "Reviewing upgrade PR...";
  commentsEl.innerHTML = "";

  const res = await fetch("/review-pr", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ diff, from_version: fromVersion, to_version: toVersion }),
  });
  const data = await res.json();
  if (!res.ok) {
    summaryEl.textContent = `Error: ${data.detail || res.statusText}`;
    return;
  }

  statusEl.textContent = data.approved ? `Approved (${data.to_version})` : `Changes Requested (${data.to_version})`;
  renderCitations(document.getElementById("review-citations"), data.citations);
  summaryEl.textContent = data.summary;

  (data.comments || []).forEach((c) => {
    const li = document.createElement("li");
    li.className = `comment-item ${c.severity}`;
    const lineLabel = c.line ? `:${c.line}` : "";
    const title = document.createElement("strong");
    title.textContent = `[${c.severity.toUpperCase()}] ${c.file}${lineLabel}`;
    const issue = document.createElement("p");
    issue.textContent = c.issue;
    const fix = document.createElement("p");
    fix.textContent = `Fix: ${c.suggested_fix}`;
    const cites = document.createElement("div");
    cites.className = "citations";
    renderCitations(cites, c.citations);
    li.append(title, issue, fix, cites);
    commentsEl.appendChild(li);
  });
  refreshUsage();
});

refreshUsage();
