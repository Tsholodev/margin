const state = {
  view: "capture",
  filter: "all",
  project: "all",
  ledger: null,
  showDone: false,
  showDismissed: false,
};

const $ = (id) => document.getElementById(id);

document.querySelectorAll(".view").forEach((button) => {
  button.addEventListener("click", () => show(button.dataset.view));
});

$("read").addEventListener("click", readNote);
$("keep").addEventListener("click", keepNote);
$("clear-reading").addEventListener("click", () => $("reading").hidden = true);
$("ask-btn").addEventListener("click", ask);
$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter") ask();
});
$("note").addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") readNote();
});
$("your-name").addEventListener("change", saveName);

boot();

async function boot() {
  const [settings, samples] = await Promise.all([
    get("/api/settings"),
    get("/api/samples"),
  ]);
  $("your-name").value = settings.your_name || "";
  const list = $("sample-list");
  samples.samples.forEach((sample) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip";
    button.textContent = sample.title;
    button.addEventListener("click", () => {
      $("title").value = "";
      $("note").value = sample.text;
      $("form-error").hidden = true;
      $("note").focus();
    });
    list.appendChild(button);
  });
  await refreshNotes();
  await refreshLedger();
}

function show(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((button) => {
    button.classList.toggle("is-on", button.dataset.view === view);
  });
  $("capture").hidden = view !== "capture";
  $("kept").hidden = view !== "capture";
  $("ledger").hidden = view !== "ledger";
  $("ask").hidden = view !== "ask";
  if (view === "ledger") refreshLedger();
}

async function readNote() {
  const error = $("form-error");
  error.hidden = true;
  try {
    const parsed = await post("/api/parse", { title: $("title").value, text: $("note").value });
    renderReading(parsed);
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
  }
}

function renderReading(parsed) {
  $("reading").hidden = false;
  $("engine").textContent = parsed.engine.startsWith("model")
    ? "Read with the model in your .env file."
    : "Read on this computer.";
  $("read-title").textContent = parsed.title;
  $("read-project").textContent = parsed.project;
  $("read-summary").textContent = parsed.summary || "No summary.";
  const box = $("read-actions");
  box.replaceChildren();
  if (!parsed.actions.length) {
    box.appendChild(el("p", "empty", "No actions in this note. You can still keep it."));
    return;
  }
  parsed.actions.forEach((action) => box.appendChild(actionCard(action, false)));
}

async function keepNote() {
  const error = $("form-error");
  error.hidden = true;
  try {
    await post("/api/notes", { title: $("title").value, text: $("note").value });
    $("reading").hidden = true;
    $("note").value = "";
    $("title").value = "";
    await refreshNotes();
    await refreshLedger();
    show("ledger");
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
  }
}

async function refreshNotes() {
  const data = await get("/api/notes");
  const box = $("note-list");
  box.replaceChildren();
  if (!data.notes.length) {
    box.appendChild(el("p", "empty", "Nothing kept yet."));
    return;
  }
  data.notes.forEach((note) => {
    const card = document.createElement("article");
    const copy = document.createElement("div");
    copy.appendChild(el("h3", "", note.title));
    copy.appendChild(el("p", "", `${note.project} · ${note.open_count} open · ${note.engine}`));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "texty";
    remove.textContent = "Remove";
    remove.addEventListener("click", async () => {
      await post("/api/notes/delete", { id: note.id });
      await refreshNotes();
      await refreshLedger();
    });
    card.append(copy, remove);
    box.appendChild(card);
  });
}

async function refreshLedger() {
  state.ledger = await get("/api/ledger");
  const count = state.ledger.open.length;
  $("open-count").textContent = count ? `(${count})` : "";
  renderLedger();
}

function renderLedger() {
  const data = state.ledger;
  if (!data) return;
  $("headline").textContent = data.brief.headline;
  renderFilters();
  const list = $("ledger-list");
  list.replaceChildren();
  const rows = filtered(data.open);
  if (!rows.length) {
    list.appendChild(el("p", "empty", data.open.length ? "Nothing in this filter." : "The ledger is empty."));
  }
  let pile = "";
  rows.forEach((action) => {
    const label = pileLabel(action.pile);
    if (state.filter === "all" && state.project === "all" && label !== pile) {
      pile = label;
      list.appendChild(el("h2", "group", label));
    }
    list.appendChild(ledgerRow(action));
  });
  renderExtra("done-block", data.done, "done", "Show done", state.showDone, () => {
    state.showDone = !state.showDone;
    renderLedger();
  });
  renderExtra("dismissed-block", data.dismissed, "dismissed", "Show dismissed", state.showDismissed, () => {
    state.showDismissed = !state.showDismissed;
    renderLedger();
  });
}

function renderFilters() {
  const filters = [
    ["all", "All open"],
    ["yours", "Yours"],
    ["waiting", "Waiting"],
    ["soon", "Due soon"],
  ];
  const box = $("filters");
  box.replaceChildren();
  filters.forEach(([id, label]) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip" + (state.filter === id ? " is-on" : "");
    button.textContent = label;
    button.addEventListener("click", () => {
      state.filter = id;
      renderLedger();
    });
    box.appendChild(button);
  });
  const projects = $("projects");
  projects.replaceChildren();
  ["all", ...state.ledger.projects].forEach((project) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip" + (state.project === project ? " is-on" : "");
    button.textContent = project === "all" ? "Every project" : project;
    button.addEventListener("click", () => {
      state.project = project;
      renderLedger();
    });
    projects.appendChild(button);
  });
}

function filtered(rows) {
  const order = { overdue: 0, today: 1, week: 2, later: 3, none: 4 };
  return rows.filter((action) => {
    if (state.project !== "all" && action.project !== state.project) return false;
    if (state.filter === "yours") return action.yours;
    if (state.filter === "waiting") return action.waiting;
    if (state.filter === "soon") return action.pile === "today" || action.pile === "overdue" || action.pile === "week";
    return true;
  }).sort((a, b) => (order[a.pile] - order[b.pile]) || (b.score - a.score));
}

function ledgerRow(action) {
  const card = document.createElement("article");
  card.className = "item " + action.pile + (action.yours ? " yours" : "") + (action.focus ? " focus" : "");
  const check = document.createElement("button");
  check.type = "button";
  check.className = "check";
  check.setAttribute("aria-label", "Mark done");
  check.addEventListener("click", () => changeAction(action.id, { status: "done" }));
  const body = document.createElement("div");
  const title = document.createElement("p");
  title.className = "task";
  title.textContent = action.text;
  if (action.urgent) {
    const flag = document.createElement("span");
    flag.className = "urgent";
    flag.textContent = "Urgent";
    title.append(document.createTextNode(" "), flag);
  }
  body.appendChild(title);
  body.appendChild(metaLine(action));
  body.appendChild(el("p", "why", action.reason || ""));
  if (action.source && action.source !== action.text) {
    body.appendChild(el("p", "source", action.source));
  }
  const tools = document.createElement("div");
  tools.className = "row";
  const due = document.createElement("input");
  due.type = "date";
  due.value = action.due || "";
  due.setAttribute("aria-label", "Due date");
  due.addEventListener("change", () => changeAction(action.id, { due: due.value }));
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.className = "texty";
  dismiss.textContent = "Dismiss";
  dismiss.addEventListener("click", () => changeAction(action.id, { status: "dismissed" }));
  tools.append(due, dismiss);
  body.appendChild(tools);
  card.append(check, body);
  return card;
}

function renderExtra(id, rows, status, label, open, toggle) {
  const box = $(id);
  box.replaceChildren();
  if (!rows.length) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "quiet";
  button.textContent = `${open ? "Hide" : label} (${rows.length})`;
  button.addEventListener("click", toggle);
  box.appendChild(button);
  if (!open) return;
  rows.forEach((action) => {
    const card = document.createElement("article");
    card.className = "item";
    const body = document.createElement("div");
    body.appendChild(el("p", "task", action.text));
    body.appendChild(metaLine(action));
    if (status === "done" || status === "dismissed") {
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "texty";
      restore.textContent = "Put back";
      restore.addEventListener("click", () => changeAction(action.id, { status: "open" }));
      body.appendChild(restore);
    }
    card.appendChild(body);
    box.appendChild(card);
  });
}

function actionCard(action) {
  const card = document.createElement("article");
  card.className = "action";
  const body = document.createElement("div");
  body.appendChild(el("p", "task", action.text));
  body.appendChild(metaLine(action));
  card.appendChild(body);
  return card;
}

function metaLine(action) {
  const line = document.createElement("p");
  line.className = "meta";
  const owner = document.createElement("span");
  owner.className = "owner" + (action.yours ? " mine" : action.owner ? "" : " none");
  owner.textContent = action.owner || "No owner";
  const bits = [pretty(action.due)];
  if (action.project) bits.push(action.project);
  const title = action.note_title || "";
  const project = (action.project || "").toLowerCase();
  if (title && !title.toLowerCase().includes(project)) bits.push(title);
  line.append(owner, document.createTextNode(" · " + bits.join(" · ")));
  return line;
}

function pileLabel(pile) {
  return {
    overdue: "Overdue",
    today: "Today",
    week: "This week",
    later: "Later",
    none: "No date",
  }[pile] || "Open";
}

async function changeAction(id, fields) {
  await post("/api/actions/" + id, fields);
  await refreshLedger();
}

async function saveName() {
  await post("/api/settings", { your_name: $("your-name").value });
  await refreshLedger();
}

async function ask() {
  const error = $("ask-error");
  error.hidden = true;
  const result = $("ask-result");
  result.replaceChildren();
  try {
    const data = await post("/api/ask", { question: $("question").value });
    result.appendChild(el("p", "summary", data.lead));
    data.quotes.forEach((quote) => {
      const card = document.createElement("article");
      card.className = "quote";
      card.appendChild(el("p", "meta", quote.title));
      card.appendChild(el("p", "", quote.text));
      result.appendChild(card);
    });
    data.actions.forEach((action) => result.appendChild(actionCard(action)));
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
  }
}

function pretty(iso) {
  if (!iso) return "No date";
  const [year, month, day] = iso.split("-").map(Number);
  if (!year || !month || !day) return iso;
  return new Date(year, month - 1, day).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
  });
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

async function get(url) {
  const response = await fetch(url);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Something went wrong");
  return data;
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Something went wrong");
  return data;
}
