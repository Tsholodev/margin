const state = {
  view: "capture",
  filter: "all",
  project: "all",
  status: "open",
  search: "",
  ledger: null,
  notes: [],
  editingAction: null,
  readInFlight: false,
  keepInFlight: false,
  actionInFlight: false,
  csrfToken: "",
  resetToken: "",
};

const $ = (id) => document.getElementById(id);

document.querySelectorAll(".view").forEach((button) => {
  button.addEventListener("click", () => show(button.dataset.view));
});
document.querySelectorAll("[data-auth-show]").forEach((button) => {
  button.addEventListener("click", () => showAuthView(button.dataset.authShow));
});
$("login-form").addEventListener("submit", login);
$("register-form").addEventListener("submit", register);
$("forgot-form").addEventListener("submit", requestPasswordReset);
$("reset-form").addEventListener("submit", resetPassword);
$("resend-verification").addEventListener("click", resendVerification);
$("sign-out").addEventListener("click", signOut);

$("note-form").addEventListener("submit", (event) => {
  event.preventDefault();
  readNote();
});
$("keep").addEventListener("click", keepNote);
$("clear-reading").addEventListener("click", () => {
  $("reading").hidden = true;
  setStatus("capture-status", "");
});
$("ask-btn").addEventListener("click", ask);
$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter") ask();
});
$("note").addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    readNote();
  }
});
$("note").addEventListener("input", updateNoteCount);
$("note").addEventListener("input", invalidateReading);
$("title").addEventListener("input", invalidateReading);
$("your-name").addEventListener("change", saveName);
$("ledger-search").addEventListener("input", (event) => {
  state.search = event.target.value.trim().toLowerCase();
  $("ledger-search-clear").hidden = !event.target.value;
  renderLedger();
});
$("ledger-search-clear").addEventListener("click", () => {
  $("ledger-search").value = "";
  state.search = "";
  $("ledger-search-clear").hidden = true;
  $("ledger-search").focus();
  renderLedger();
});
document.querySelectorAll(".status-filter").forEach((button) => {
  button.addEventListener("click", () => {
    state.status = button.dataset.status;
    renderLedger();
  });
});
$("new-action").addEventListener("click", () => openActionDialog());
$("action-form").addEventListener("submit", (event) => {
  event.preventDefault();
  saveAction();
});
["close-action-dialog", "cancel-action"].forEach((id) => {
  $(id).addEventListener("click", () => $("action-dialog").close());
});
document.querySelectorAll(".question-suggestion").forEach((button) => {
  button.addEventListener("click", () => {
    $("question").value = button.dataset.question;
    $("question").focus();
  });
});

updateNoteCount();
boot();

async function boot() {
  const params = new URLSearchParams(window.location.search);
  const verificationToken = params.get("verify");
  const resetToken = params.get("reset");
  if (verificationToken) {
    window.history.replaceState({}, "", window.location.pathname);
    try {
      const result = await authPost("/api/auth/verify", { token: verificationToken });
      showAuthView("login");
      setAuthStatus(result.message);
    } catch (error) {
      showAuthError(error.message);
      showAuthView("login");
    }
    return;
  }
  if (resetToken) {
    state.resetToken = resetToken;
    window.history.replaceState({}, "", window.location.pathname);
    showAuthView("reset");
  }
  try {
    const session = await get("/api/auth/session");
    if (!session.authenticated) return;
    state.csrfToken = session.csrf_token;
    showWorkspace(session.user);
    await bootWorkspace();
  } catch (error) {
    showAuthError(`Margin couldn't check your sign-in. ${error.message}`);
  }
}

function showWorkspace(user) {
  $("auth-screen").hidden = true;
  document.querySelector(".app-shell").hidden = false;
  $("account-email").textContent = user.email;
}

function showAuthView(view) {
  document.querySelectorAll("[data-auth-view]").forEach((form) => {
    form.hidden = form.dataset.authView !== view;
  });
  const headings = {
    login: "A little more clarity, every day.",
    register: "Make room for what matters.",
    forgot: "Get back into your workspace.",
    reset: "Choose a new password.",
  };
  $("auth-heading").textContent = headings[view] || headings.login;
  $("resend-verification").hidden = true;
  clearAuthError();
  setAuthStatus("");
}

async function login(event) {
  event.preventDefault();
  setAuthStatus("");
  clearAuthError();
  $("resend-verification").hidden = true;
  const button = $("login-form").querySelector('[type="submit"]');
  setFormBusy(button, true, "Signing in…");
  try {
    const result = await authPost("/api/auth/login", {
      email: $("login-email").value,
      password: $("login-password").value,
    });
    state.csrfToken = result.csrf_token;
    showWorkspace(result.user);
    await bootWorkspace();
  } catch (error) {
    showAuthError(error.message);
    if (error.status === 403) $("resend-verification").hidden = false;
  } finally {
    setFormBusy(button, false);
  }
}

async function register(event) {
  event.preventDefault();
  setAuthStatus("");
  clearAuthError();
  const button = $("register-form").querySelector('[type="submit"]');
  setFormBusy(button, true, "Creating account…");
  try {
    const result = await authPost("/api/auth/register", {
      email: $("register-email").value,
      password: $("register-password").value,
    });
    showAuthView("login");
    $("login-email").value = $("register-email").value;
    setAuthStatus(result.message);
    $("register-form").reset();
  } catch (error) {
    showAuthError(error.message);
  } finally {
    setFormBusy(button, false);
  }
}

async function resendVerification() {
  clearAuthError();
  setAuthStatus("");
  try {
    const result = await authPost("/api/auth/resend-verification", {
      email: $("login-email").value,
    });
    setAuthStatus(result.message);
  } catch (error) {
    showAuthError(error.message);
  }
}

async function requestPasswordReset(event) {
  event.preventDefault();
  clearAuthError();
  setAuthStatus("");
  const button = $("forgot-form").querySelector('[type="submit"]');
  setFormBusy(button, true, "Sending link…");
  try {
    const result = await authPost("/api/auth/password-reset", {
      email: $("forgot-email").value,
    });
    setAuthStatus(result.message);
  } catch (error) {
    showAuthError(error.message);
  } finally {
    setFormBusy(button, false);
  }
}

async function resetPassword(event) {
  event.preventDefault();
  clearAuthError();
  setAuthStatus("");
  const button = $("reset-form").querySelector('[type="submit"]');
  setFormBusy(button, true, "Resetting password…");
  try {
    const result = await authPost("/api/auth/reset-password", {
      token: state.resetToken,
      password: $("reset-password").value,
    });
    state.resetToken = "";
    $("reset-form").reset();
    showAuthView("login");
    setAuthStatus(result.message);
  } catch (error) {
    showAuthError(error.message);
  } finally {
    setFormBusy(button, false);
  }
}

async function signOut() {
  const button = $("sign-out");
  button.disabled = true;
  try {
    await post("/api/auth/logout", {});
    state.csrfToken = "";
    document.querySelector(".app-shell").hidden = true;
    $("auth-screen").hidden = false;
    $("login-form").reset();
    showAuthView("login");
    setAuthStatus("You have signed out.");
  } catch (error) {
    showError("app-error", `You couldn't be signed out. ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function setFormBusy(button, busy, label) {
  if (!button) return;
  if (!button.dataset.readyLabel) button.dataset.readyLabel = button.querySelector(".button-label").textContent;
  button.disabled = busy;
  button.setAttribute("aria-busy", String(busy));
  button.querySelector(".button-label").textContent = busy ? label : button.dataset.readyLabel;
}

function setAuthStatus(message) {
  $("auth-status").textContent = message;
}

function showAuthError(message) {
  $("auth-error").textContent = message;
  $("auth-error").hidden = false;
}

function clearAuthError() {
  $("auth-error").textContent = "";
  $("auth-error").hidden = true;
}

async function bootWorkspace() {
  try {
    const [settings, samples] = await Promise.all([
      get("/api/settings"),
      get("/api/samples"),
    ]);
    $("your-name").value = settings.your_name || "";
    renderSamples(samples.samples);
    await Promise.all([refreshNotes(), refreshLedger()]);
  } catch (error) {
    showError("app-error", `Margin couldn't load your workspace. ${error.message}`);
  }
}

function renderSamples(samples) {
  const list = $("sample-list");
  list.replaceChildren();
  samples.forEach((sample) => {
    const button = el("button", "sample-button", sample.title);
    button.type = "button";
    button.addEventListener("click", () => {
      $("title").value = "";
      $("note").value = sample.text;
      updateNoteCount();
      clearError("form-error");
      setStatus("capture-status", "Sample loaded. Make it your own or read it as-is.");
      $("note").focus();
    });
    list.appendChild(button);
  });
}

function show(view) {
  if (!["capture", "ledger", "ask"].includes(view)) return;
  state.view = view;
  document.querySelectorAll(".view").forEach((button) => {
    const selected = button.dataset.view === view;
    button.classList.toggle("is-on", selected);
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  $("capture").hidden = view !== "capture";
  $("ledger").hidden = view !== "ledger";
  $("ask").hidden = view !== "ask";
  if (view === "ledger") refreshLedger().catch((error) => {
    showError("ledger-error", error.message);
  });
}

async function readNote() {
  if (state.readInFlight) return;
  clearError("form-error");
  clearError("app-error");
  const text = $("note").value;
  if (!text.trim()) {
    showError("form-error", "Add a note before asking Margin to read it.");
    $("note").focus();
    return;
  }

  state.readInFlight = true;
  setStatus("capture-status", "Finding the decisions and next steps…");
  setBusy("read", true, "Reading note…");
  try {
    const parsed = await post("/api/parse", { title: $("title").value, text });
    renderReading(parsed, text);
    setStatus("capture-status", "Preview ready. Review it before adding it to the ledger.");
  } catch (error) {
    showError("form-error", error.message);
    setStatus("capture-status", "");
  } finally {
    state.readInFlight = false;
    setBusy("read", false);
  }
}

function renderReading(parsed, originalText) {
  $("reading").hidden = false;
  $("engine").textContent = parsed.engine.startsWith("model")
    ? "Model-assisted reading"
    : "Read with Margin's local rules";
  $("read-original").textContent = originalText;
  $("read-title").textContent = parsed.title || "Untitled note";
  $("read-project").textContent = parsed.project || "General";
  $("read-summary").textContent = parsed.summary || "No summary was found in this note.";
  $("action-count").textContent = `${parsed.actions.length} ${parsed.actions.length === 1 ? "action" : "actions"}`;

  const box = $("read-actions");
  box.replaceChildren();
  if (!parsed.actions.length) {
    box.appendChild(emptyState("No next steps found", "You can still save this note for context."));
  } else {
    parsed.actions.forEach((action) => box.appendChild(actionCard(action, true)));
  }
  $("reading").querySelector("details").open = true;
  $("reading").scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function keepNote() {
  if (state.keepInFlight) return;
  clearError("form-error");
  const text = $("note").value;
  if (!text.trim()) {
    showError("form-error", "Add a note before saving it.");
    $("note").focus();
    return;
  }

  state.keepInFlight = true;
  setBusy("keep", true, "Saving note…");
  setStatus("capture-status", "Saving your note and its actions…");
  let saved;
  try {
    saved = await post("/api/notes", { title: $("title").value, text });
  } catch (error) {
    showError("form-error", error.message);
    setStatus("capture-status", "");
    setBusy("keep", false);
    state.keepInFlight = false;
    return;
  }

  $("reading").hidden = true;
  $("note").value = "";
  $("title").value = "";
  updateNoteCount();
  setStatus("capture-status", `“${saved.title}” is in the ledger.`);
  setBusy("keep", false);
  state.keepInFlight = false;
  show("ledger");

  try {
    await Promise.all([refreshNotes(), refreshLedger()]);
  } catch (error) {
    showError("app-error", `The note was saved, but the workspace could not refresh. ${error.message}`);
  }
}

async function refreshNotes() {
  const data = await get("/api/notes");
  state.notes = data.notes;
  const box = $("note-list");
  box.replaceChildren();
  if (!data.notes.length) {
    box.appendChild(emptyState("Your note library is empty", "Saved notes will stay here for when you need the context."));
    return;
  }

  data.notes.forEach((note) => {
    const card = el("article", "saved-note");
    const copy = el("div", "saved-note-copy");
    copy.appendChild(el("h3", "", note.title));
    const detail = [
      note.project || "General",
      `${note.open_count} open ${note.open_count === 1 ? "action" : "actions"}`,
      note.engine || "local",
    ];
    copy.appendChild(el("p", "", detail.join(" · ")));

    const tools = el("div", "saved-note-tools");
    const open = el("button", "text-button", "Open");
    open.type = "button";
    open.setAttribute("aria-label", `Open note: ${note.title}`);
    open.addEventListener("click", () => openSavedNote(note));
    const remove = el("button", "text-button", "Remove");
    remove.type = "button";
    remove.setAttribute("aria-label", `Remove note: ${note.title}`);
    remove.addEventListener("click", () => removeNote(note, remove));
    tools.append(open, remove);
    card.append(copy, tools);
    box.appendChild(card);
  });
}

async function openSavedNote(note) {
  setStatus("notes-status", `Opening “${note.title}”…`);
  try {
    const saved = await get(`/api/notes/${note.id}`);
    $("title").value = saved.title || "";
    $("note").value = saved.body || "";
    updateNoteCount();
    $("reading").hidden = true;
    show("capture");
    setStatus("notes-status", "");
    setStatus("capture-status", "Saved note loaded. Edit it or read it again.");
    $("note").focus();
  } catch (error) {
    showError("notes-error", error.message);
    setStatus("notes-status", "");
  }
}

async function removeNote(note, button) {
  clearError("notes-error");
  button.disabled = true;
  setStatus("notes-status", `Removing “${note.title}”…`);
  try {
    await post("/api/notes/delete", { id: note.id });
    await Promise.all([refreshNotes(), refreshLedger()]);
    setStatus("notes-status", `“${note.title}” was removed.`);
  } catch (error) {
    button.disabled = false;
    showError("notes-error", error.message);
    setStatus("notes-status", "");
  }
}

async function refreshLedger() {
  setStatus("ledger-status", "Loading the latest ledger…");
  try {
    state.ledger = await get("/api/ledger");
  } finally {
    setStatus("ledger-status", "");
  }
  const data = state.ledger;
  $("open-count").textContent = data.open.length ? data.open.length : "";
  $("open-total").textContent = data.open.length;
  $("done-total").textContent = data.done.length;
  $("open-filter-count").textContent = data.open.length;
  $("done-filter-count").textContent = data.done.length;
  $("dismissed-filter-count").textContent = data.dismissed.length;
  $("headline").textContent = data.brief.headline;
  $("ledger-today").textContent = pretty(data.today);
  renderLedger();
}

function renderLedger() {
  const data = state.ledger;
  if (!data) return;
  renderFilters();
  document.querySelectorAll(".status-filter").forEach((button) => {
    const selected = button.dataset.status === state.status;
    button.classList.toggle("is-on", selected);
    button.setAttribute("aria-pressed", String(selected));
  });
  $("filters").hidden = state.status !== "open";

  const list = $("ledger-list");
  list.replaceChildren();
  const rows = filtered(data[state.status], state.status === "open");
  if (!rows.length) {
    const messages = {
      open: ["Nothing on the list yet", "Save a note or create an action to get started."],
      done: ["No completed actions", "Actions you complete will appear here."],
      dismissed: ["No dismissed actions", "Dismissed actions will appear here."],
    };
    list.appendChild(emptyState(
      state.status === "open" && data.open.length ? "No actions match these filters" : messages[state.status][0],
      state.status === "open" && data.open.length ? "Try another search or clear a filter." : messages[state.status][1],
    ));
  }

  let pile = "";
  rows.forEach((action) => {
    if (state.status === "open") {
      const label = pileLabel(action.pile);
      if (!state.search && state.filter === "all" && state.project === "all" && label !== pile) {
        pile = label;
        list.appendChild(el("h2", "group", label));
      }
    }
    list.appendChild(ledgerRow(action));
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
    const button = el("button", `filter-button${state.filter === id ? " is-on" : ""}`, label);
    button.type = "button";
    button.setAttribute("aria-pressed", String(state.filter === id));
    button.addEventListener("click", () => {
      state.filter = id;
      renderLedger();
    });
    box.appendChild(button);
  });

  const projects = $("projects");
  projects.replaceChildren();
  const availableProjects = ["all", ...state.ledger.projects];
  if (!availableProjects.includes(state.project)) state.project = "all";
  availableProjects.forEach((project) => {
    const label = project === "all" ? "Every project" : project;
    const button = el("button", `project-button${state.project === project ? " is-on" : ""}`, label);
    button.type = "button";
    button.setAttribute("aria-pressed", String(state.project === project));
    button.addEventListener("click", () => {
      state.project = project;
      renderLedger();
    });
    projects.appendChild(button);
  });
}

function filtered(rows, openOnly = false) {
  const order = { overdue: 0, today: 1, week: 2, later: 3, none: 4 };
  return rows.filter((action) => {
    if (state.project !== "all" && action.project !== state.project) return false;
    if (openOnly && state.filter === "yours" && !action.yours) return false;
    if (openOnly && state.filter === "waiting" && !action.waiting) return false;
    if (openOnly && state.filter === "soon" && !["today", "overdue", "week"].includes(action.pile)) return false;
    if (state.search) {
      const searchable = [action.text, action.owner, action.project, action.note_title, action.source]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!searchable.includes(state.search)) return false;
    }
    return true;
  }).sort((a, b) => {
    if (!openOnly) return (a.due || "9999-99-99").localeCompare(b.due || "9999-99-99");
    return (order[a.pile] - order[b.pile]) || (b.score - a.score);
  });
}

function ledgerRow(action) {
  const card = el("article", `item ${action.pile}${action.yours ? " yours" : ""}${action.focus ? " focus" : ""}`);
  if (action.status === "open") {
    const check = el("button", "check");
    check.type = "button";
    check.setAttribute("aria-label", `Mark ${action.text} done`);
    check.addEventListener("click", () => changeAction(action.id, { status: "done" }, check, "Action marked complete."));
    card.appendChild(check);
  } else {
    card.appendChild(el("span", `status-mark ${action.status}`, action.status === "done" ? "Done" : "Dismissed"));
  }

  const body = document.createElement("div");
  const title = el("p", "task", action.text);
  if (action.urgent) {
    const flag = el("span", "urgent", "Priority");
    title.append(document.createTextNode(" "), flag);
  }
  body.append(title, metaLine(action));
  if (action.reason) body.appendChild(el("p", "why", action.reason));
  if (action.source && action.source !== action.text) body.appendChild(el("p", "source", action.source));

  const tools = el("div", "item-tools");
  const edit = el("button", "text-button", "Edit");
  edit.type = "button";
  edit.addEventListener("click", () => openActionDialog(action));
  tools.appendChild(edit);
  if (action.status === "open") {
    const due = document.createElement("input");
    due.type = "date";
    due.className = "due-input";
    due.value = action.due || "";
    due.setAttribute("aria-label", `Due date for ${action.text}`);
    due.addEventListener("change", () => changeAction(action.id, { due: due.value }, due, "Due date updated."));
    const dismiss = el("button", "text-button", "Dismiss");
    dismiss.type = "button";
    dismiss.addEventListener("click", () => changeAction(action.id, { status: "dismissed" }, dismiss, "Action dismissed."));
    tools.append(due, dismiss);
  } else {
    const reopen = el("button", "text-button", "Reopen");
    reopen.type = "button";
    reopen.addEventListener("click", () => changeAction(action.id, { status: "open" }, reopen, "Action reopened."));
    tools.appendChild(reopen);
  }
  const remove = el("button", "text-button", "Delete");
  remove.type = "button";
  remove.addEventListener("click", () => deleteAction(action, remove));
  tools.appendChild(remove);
  body.appendChild(tools);
  card.appendChild(body);
  return card;
}

function openActionDialog(action = null) {
  state.editingAction = action;
  clearError("action-form-error");
  $("action-form").reset();
  $("action-dialog-title").textContent = action ? "Edit action" : "New action";
  $("save-action").querySelector(".button-label").textContent = action ? "Save changes" : "Save action";

  const noteSelect = $("action-note");
  noteSelect.replaceChildren();
  noteSelect.appendChild(new Option("Choose a saved note", ""));
  state.notes.forEach((note) => {
    noteSelect.appendChild(new Option(note.title, note.id));
  });
  noteSelect.disabled = Boolean(action);
  if (action) {
    noteSelect.value = String(action.note_id);
    $("action-text").value = action.text;
    $("action-owner").value = action.owner || "";
    $("action-due").value = action.due || "";
    $("action-urgent").checked = action.urgent;
  }
  $("save-action").disabled = !state.notes.length;
  if (!state.notes.length) {
    showError("action-form-error", "Save a note first so this action has a source.");
  }
  $("action-dialog").showModal();
  if (state.notes.length) $("action-text").focus();
}

async function saveAction() {
  if (state.actionInFlight) return;
  clearError("action-form-error");
  const payload = {
    text: $("action-text").value.trim(),
    owner: $("action-owner").value.trim() || null,
    due: $("action-due").value || null,
    urgent: $("action-urgent").checked,
  };
  state.actionInFlight = true;
  setBusy("save-action", true, "Saving…");
  let saved = false;
  try {
    if (state.editingAction) {
      await post(`/api/actions/${state.editingAction.id}`, payload);
    } else {
      payload.note_id = Number($("action-note").value);
      await post("/api/actions", payload);
    }
    saved = true;
    $("action-dialog").close();
  } catch (error) {
    showError("action-form-error", error.message);
  } finally {
    setBusy("save-action", false);
    state.actionInFlight = false;
  }
  if (saved) {
    try {
      if (!state.editingAction) state.status = "open";
      await Promise.all([refreshLedger(), refreshNotes()]);
      setStatus("ledger-status", state.editingAction ? "Action updated." : "Action added.");
    } catch (error) {
      showError("ledger-error", `The action was saved, but the ledger could not refresh. ${error.message}`);
    }
  }
}

async function deleteAction(action, button) {
  if (!window.confirm(`Delete “${action.text}” permanently?`)) return;
  clearError("ledger-error");
  button.disabled = true;
  setStatus("ledger-status", "Deleting action…");
  try {
    await deleteRequest(`/api/actions/${action.id}`);
    await Promise.all([refreshLedger(), refreshNotes()]);
    setStatus("ledger-status", "Action deleted.");
  } catch (error) {
    button.disabled = false;
    showError("ledger-error", error.message);
    setStatus("ledger-status", "");
  }
}

function actionCard(action, preview = false) {
  const card = el("article", preview ? "action-preview" : "action-preview");
  const title = el("p", "task", action.text);
  if (action.urgent) title.append(document.createTextNode(" "), el("span", "urgent", "Priority"));
  card.appendChild(title);
  card.appendChild(metaLine(action));
  return card;
}

function metaLine(action) {
  const line = el("p", "meta");
  const owner = el("span", `owner${action.yours ? " mine" : action.owner ? "" : " none"}`, action.owner || "No owner");
  const bits = [pretty(action.due)];
  if (action.project) bits.push(action.project);
  const title = action.note_title || "";
  const project = (action.project || "").toLowerCase();
  if (title && !title.toLowerCase().includes(project)) bits.push(title);
  line.append(owner, document.createTextNode(bits.filter(Boolean).join(" · ")));
  return line;
}

function pileLabel(pile) {
  return {
    overdue: "Overdue",
    today: "Today",
    week: "This week",
    later: "Later",
    none: "No due date",
  }[pile] || "Open";
}

async function changeAction(id, fields, control, successMessage) {
  clearError("ledger-error");
  if (control) control.disabled = true;
  setStatus("ledger-status", "Updating action…");
  try {
    await post(`/api/actions/${id}`, fields);
    await refreshLedger();
    setStatus("ledger-status", successMessage);
  } catch (error) {
    if (control) control.disabled = false;
    showError("ledger-error", error.message);
    setStatus("ledger-status", "");
  }
}

async function saveName() {
  clearError("app-error");
  setStatus("settings-status", "Saving…");
  $("your-name").disabled = true;
  try {
    const saved = await post("/api/settings", { your_name: $("your-name").value });
    $("your-name").value = saved.your_name || "";
    setStatus("settings-status", "Name saved.");
    if (state.ledger) await refreshLedger();
  } catch (error) {
    showError("app-error", `Your name could not be saved. ${error.message}`);
    setStatus("settings-status", "");
  } finally {
    $("your-name").disabled = false;
  }
}

async function ask() {
  clearError("ask-error");
  $("ask-result").replaceChildren();
  $("ask-engine").hidden = true;
  const question = $("question").value.trim();
  if (!question) {
    showError("ask-error", "Enter a question about a note you’ve saved.");
    $("question").focus();
    return;
  }

  setStatus("ask-status", "Searching your saved notes…");
  setBusy("ask-btn", true, "Looking through notes…");
  try {
    const data = await post("/api/ask", { question });
    renderAnswer(data);
    $("ask-engine").textContent = data.engine === "model" ? "Model-assisted answer" : "Matched from saved notes";
    $("ask-engine").hidden = false;
    setStatus("ask-status", "Search complete.");
  } catch (error) {
    showError("ask-error", error.message);
    setStatus("ask-status", "");
  } finally {
    setBusy("ask-btn", false);
  }
}

function renderAnswer(data) {
  const result = $("ask-result");
  result.replaceChildren();
  result.appendChild(el("p", "answer-lead", data.lead));
  data.quotes.forEach((quote) => {
    const card = el("article", "quote-card");
    card.appendChild(el("p", "quote-title", quote.title));
    card.appendChild(el("p", "quote-text", quote.text));
    result.appendChild(card);
  });
  data.actions.forEach((action) => result.appendChild(actionCard(action)));
}

function updateNoteCount() {
  const count = $("note").value.length;
  $("note-count").textContent = `${count.toLocaleString()} / 100,000`;
}

function invalidateReading() {
  if ($("reading").hidden) return;
  $("reading").hidden = true;
  setStatus("capture-status", "The note changed. Read it again to refresh the preview.");
}

function pretty(iso) {
  if (!iso) return "No date";
  const [year, month, day] = iso.split("-").map(Number);
  if (!year || !month || !day) return iso;
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
  });
}

function emptyState(title, message) {
  const state = el("div", "empty-state");
  state.append(el("strong", "", title), el("span", "", message));
  return state;
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function setBusy(id, busy, label = "") {
  const button = $(id);
  if (!button) return;
  const text = button.querySelector(".button-label");
  if (busy) {
    if (!button.dataset.readyLabel && text) button.dataset.readyLabel = text.textContent;
    if (text && label) text.textContent = label;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  } else {
    if (text && button.dataset.readyLabel) text.textContent = button.dataset.readyLabel;
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

function setStatus(id, message) {
  $(id).textContent = message;
}

function showError(id, message) {
  const target = $(id);
  target.textContent = message;
  target.hidden = false;
}

function clearError(id) {
  const target = $(id);
  target.textContent = "";
  target.hidden = true;
}

async function get(url) {
  return readResponse(await fetch(url));
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrfToken },
    body: JSON.stringify(body),
  });
  return readResponse(response);
}

async function deleteRequest(url) {
  return readResponse(await fetch(url, {
    method: "DELETE",
    headers: { "X-CSRF-Token": state.csrfToken },
  }));
}

async function authPost(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return readResponse(response);
}

async function readResponse(response) {
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error(response.ok ? "The server returned an unreadable response." : `Request failed (${response.status}).`);
  }
  if (!response.ok) {
    const error = new Error(data.error || `Request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return data;
}
