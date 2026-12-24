"use strict";
const $ = (s) => document.querySelector(s);
const view = $("#view");
const LABEL = { restored: "Code is back", revisited: "Tried again", moved: "Code has moved", standing: "Still reverted" };
let overview, filter = "all", last = null, shown = 40, repo = "";
const withRepo = (path) => (repo ? `${path}?repo=${encodeURIComponent(repo)}` : path);
const WHY = { bm25_relative: "keyword score vs. rivals", word_coverage: "your words found", similarity: "topic similarity",
  similarity_relative: "similarity vs. rivals", path_overlap: "same files", name_overlap: "same file names",
  folder_overlap: "same folders", title_in_query: "its title in your text", query_in_doc: "your terms in the record",
  rank_prior: "first-pass rank", bm25_margin: "lead over next match", attempt_breadth: "size of the old change", query_length: "length of your text" };

// Everything from the repository is added as text, never as HTML.
function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter((k) => k !== null && k !== false));
  return node;
}
const day = (d) => d.slice(0, 10);
const link = (text, url) => (url && url.startsWith("https://") ? el("a", { href: url, target: "_blank", rel: "noopener" }, text) : el("span", {}, text));

async function api(path, body) {
  const res = await fetch(path, body ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : "The request failed.");
  }
  return res.json();
}

function meter(label, value) {
  const fill = el("u");
  fill.style.width = `${Math.round(value * 100)}%`;
  return el("span", { title: `${label}: ${Math.round(value * 100)}%` }, label, el("i", {}, fill));
}

function row(r, matched) {
  const files = r.files.slice(0, 2).join("  ") + (r.files.length > 2 ? `  +${r.files.length - 2}` : "");
  const body = el("span", {}, el("b", {}, r.title), el("small", {}, files));
  if (matched) body.append(el("span", { className: "meter" }, el("strong", {}, `Model score ${Math.round(r.confidence * 100)}`), meter("Words", r.signals.words), meter("Meaning", r.signals.meaning), meter("Files", r.signals.files)),
    el("small", { className: "why" }, r.why.map(([name, v]) => `${v >= 0 ? "+" : "−"} ${WHY[name] || name}`).join(" · ")));
  const b = el("button", { className: "row" + (matched && !r.strong ? " weak" : ""), type: "button" },
    el("time", {}, day(r.ended_on)), body, el("span", { className: `stamp ${r.today.status}` }, LABEL[r.today.status]));
  b.onclick = () => { location.hash = r.id; };
  return b;
}

function ledger() {
  const records = overview.records.filter((r) => filter === "all" || r.today.status === filter);
  const tools = el("div", { className: "tools" }, ...["all", "standing", "revisited", "restored", "moved"].map((k) => {
    const n = k === "all" ? overview.records.length : overview.records.filter((r) => r.today.status === k).length;
    const b = el("button", { type: "button" }, `${k === "all" ? "Everything" : LABEL[k]} ${n}`);
    b.setAttribute("aria-pressed", String(filter === k));
    b.onclick = () => { filter = k; shown = 40; ledger(); };
    return b;
  }));
  const more = records.length > shown && el("button", { className: "text-btn", type: "button", onclick: () => { shown += 40; ledger(); } }, "Show older");
  view.replaceChildren(el("h1", { className: "lead" }, "Changes this project has already taken back"),
    el("p", { className: "sub" }, "Before you write it, see whether someone shipped it once and had to undo it."),
    tools, ...records.slice(0, shown).map((r) => row(r, false)), more || "");
}

function results() {
  const { warning, results: found } = last;
  const back = el("button", { className: "back", type: "button" }, "← All records");
  back.onclick = () => { last = null; ledger(); };
  view.replaceChildren(back,
    el("h1", { className: "lead" }, warning ? "Read this before you start" : "Nothing close enough to warn about"),
    el("p", { className: "sub" }, warning ? "Solid rows are close matches. Faded rows are weaker leads." : "That is not proof it is safe. These are the nearest records, all below the warning line."),
    ...found.map((r) => row(r, true)));
}

function diffBlock(diff) {
  const cls = (l) => (/^(@@|diff |index |--- |\+\+\+ )/.test(l) ? "hunk" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : "");
  return el("pre", { tabIndex: 0 }, ...diff.split("\n").map((l) => el("span", { className: cls(l) }, l || " ")));
}

async function detail(id) {
  const r = await api(withRepo(`/api/graves/${encodeURIComponent(id)}`));
  const back = el("button", { className: "back", type: "button" }, last ? "← Matches" : "← All records");
  back.onclick = () => { location.hash = ""; };
  const step = (date, cls, ...kids) => el("li", { className: cls }, el("time", {}, day(date)), ...kids);
  const steps = [step(r.tried_on, "", el("div", {}, "Tried by " + r.author + " · ", link(r.id, r.url)))];
  const reason = el("blockquote", {}, r.reason || "No reason was written down. Ask the people involved before retrying.");
  steps.push(step(r.ended_on, "end",
    el("div", {}, r.undone_by ? "Reverted by " + r.undone_by.author + " · " : "Closed without merging", r.undone_by ? link(r.undone_by.sha.slice(0, 12), r.undone_by.url) : ""), reason));
  for (const f of r.follow_ups) steps.push(step(f.date, "", el("div", {}, `Came up again: ${f.title} (${f.sha.slice(0, 12)})`)));

  let model = null;
  if (overview.model && r.reason) {
    model = el("button", { className: "text-btn", type: "button" }, "Summarise what to check");
    model.onclick = async () => {
      model.disabled = true;
      try {
        const { summary } = await api(withRepo(`/api/graves/${r.id}/summary`), {});
        model.replaceWith(el("p", { className: "sub" }, summary ? `Model summary, verify against the quote: ${summary}` : "The history does not give enough to summarise."));
      } catch (e) { model.textContent = e.message; model.disabled = false; }
    };
  }
  view.replaceChildren(back, el("h1", { className: "lead" }, r.title),
    el("p", {}, el("span", { className: `stamp ${r.today.status}` }, LABEL[r.today.status]), " ", r.today.summary),
    el("ol", { className: "timeline" }, ...steps), model || "",
    el("h2", {}, "What the change did"), diffBlock(r.diff));
  window.scrollTo(0, 0);
}

function route() {
  const id = location.hash.slice(1);
  if (id) detail(id).catch((e) => view.replaceChildren(el("p", {}, e.message)));
  else if (last) results();
  else ledger();
}

$("#form").onsubmit = async (event) => {
  event.preventDefault();
  const text = $("#desc").value.trim();
  const isDiff = /^(diff --git|\+\+\+ b\/)/m.test(text);
  view.replaceChildren(el("p", { className: "sub" }, "Reading the history…"));
  try {
    last = await api("/api/check", { repo, description: isDiff ? "" : text, diff: isDiff ? text : "", files: $("#files").value.split(/[\s,]+/).filter(Boolean) });
    if (location.hash) location.hash = ""; else results();
    if (window.innerWidth <= 820) view.scrollIntoView();
  } catch (e) { view.replaceChildren(el("p", {}, e.message)); }
};
$("#desc").onkeydown = (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") $("#form").requestSubmit(); };
$("#examples").onclick = (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $("#desc").value = b.dataset.d; $("#files").value = b.dataset.f; $("#form").requestSubmit();
};
window.onhashchange = route;

async function open_(name) {
  repo = name;
  overview = await api(withRepo("/api/overview"));
  repo = overview.key;
  filter = "all"; shown = 40; last = null;
  const pick = $("#repo");
  pick.replaceChildren(...overview.repositories.map((n) => el("option", { value: n, selected: n === repo }, n)));
  $("#scope").textContent = `${Number(overview.commits).toLocaleString("en-US")} commits read · ${overview.graves} rolled back`;
  // The sample questions are about Django, so only offer them there.
  $("#examples").hidden = repo !== "django";
  route();
}
const fail = (e) => view.replaceChildren(el("p", {}, e.message));
$("#repo").onchange = (e) => { history.replaceState(null, "", location.pathname); open_(e.target.value).catch(fail); };
open_("").catch(fail);
