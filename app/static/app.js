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

refreshUsage();
