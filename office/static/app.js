import { el, review } from "./review.js";

const app = document.getElementById("app"), say = document.getElementById("say");
const company = document.body.dataset.company;
let me = null, poll = 0, open = null, stage = "review", asked = 0, sayTimer = 0;
const filter = { q: "", kind: "" };
let showAside = false;

async function call(path, method = "GET", body) {
  const raw = body instanceof FormData;
  let r;
  try {
    r = await fetch("api/" + path, { method, headers: { "X-Office": "1", ...(body && !raw ? { "Content-Type": "application/json" } : {}) }, body: raw ? body : body && JSON.stringify(body) });
  } catch { throw new Error("No connection. Please try again."); }
  const out = await r.json().catch(() => ({ error: "Something went wrong. Please try again." }));
  if (r.status === 401 && path !== "login") { me = null; gate(); }
  if (!r.ok) throw Object.assign(new Error(out.error ?? "Something went wrong."), { status: r.status });
  return out;
}

function tell(text) {
  clearTimeout(sayTimer);
  say.textContent = text;
  sayTimer = setTimeout(() => { say.textContent = ""; }, Math.max(4000, text.length * 70));
}

const tryTo = (fn) => async (...a) => { try { await fn(...a); } catch (e) { tell(e.message); } };

function cash(v, cur) {
  if (v === "" || v === null || v === undefined || Number.isNaN(Number(v))) return String(v ?? "");
  try { return new Intl.NumberFormat("en-US", { style: "currency", currency: cur || "USD" }).format(v); } catch { return Number(v).toFixed(2) + " " + cur; }
}

const asDate = (v) => /^\d{4}-\d\d-\d\d/.test(v) ? new Date(v.slice(0, 10) + "T00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : v;
const asMonth = (v) => new Date(v + "-01T00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
const from = { mail: "email", drive: "Google Drive", upload: "upload", sample: "sample" };
const visitor = () => me.demo && me.name === "You";

// Sign-in

function gate() {
  clearTimeout(poll);
  const err = el("p", { class: "err", role: "alert" });
  const form = el("form", { onsubmit: async (e) => {
    e.preventDefault();
    err.textContent = "";
    try { await call("login", "POST", Object.fromEntries(new FormData(e.target))); await start(); } catch (x) { err.textContent = x.message; }
  } },
  el("label", {}, "Email", el("input", { name: "email", type: "email", autocomplete: "username", required: true })),
  el("label", {}, "Password", el("input", { name: "password", type: "password", autocomplete: "current-password", required: true })),
  err, el("button", { class: "btn main" }, "Sign in"));
  app.replaceChildren(el("main", { class: "gate" }, el("h1", {}, company + " back office"), form));
  form.querySelector("input").focus();
}

function frame(here, ...parts) {
  const link = (href, text, on) => el("a", { href, "aria-current": on ? "page" : undefined }, text);
  const out = el("button", { onclick: tryTo(async () => { await call("logout", "POST", {}); me = null; gate(); }) }, "Sign out, " + me.name);
  app.replaceChildren(
    el("header", { class: "top" }, el("b", {}, company), link("#/", "Documents", here === "docs"), link("#/numbers", "Numbers and files", here === "numbers"), visitor() ? null : out),
    el("main", {}, ...parts));
}

// Documents

function picker() {
  const i = el("input", { type: "file", multiple: true, hidden: true, accept: ".pdf,.jpg,.jpeg,.png,.webp,.docx", onchange: () => { send([...i.files]); i.value = ""; } });
  return [el("button", { class: "btn main", onclick: () => i.click() }, "Add documents"), i];
}

const send = tryTo(async (files) => {
  if (!files.length) return;
  const big = files.find((f) => f.size > me.max_mb * 1e6);
  if (big) throw new Error(`${big.name} is larger than ${me.max_mb} MB.`);
  const form = new FormData();
  for (const f of files) form.append("files", f);
  tell(files.length === 1 ? "Sending one file." : `Sending ${files.length} files.`);
  const { added } = await call("documents", "POST", form);
  const bad = added.filter((d) => d.status !== "queued");
  tell(bad.length ? bad.map((d) => d.note).join(" ") : "Received. Claude is reading.");
  stage = bad.length === added.length ? "review" : "reading";
  if (atDocs()) await docs(); else location.hash = "#/";
});

const atDocs = () => ["", "#/"].includes(location.hash);

function card(d, full) {
  const look = [];
  if (full && d.status === "failed") look.push(el("mark", {}, "Not read."), " ", d.note);
  else if (full) {
    if (d.marks) look.push(el("mark", {}, d.marks === 1 ? "1 value to check." : `${d.marks} values to check.`), " ");
    look.push(d.note || (d.marks ? "" : "Ready to approve."));
  }
  const kind = d.kind === "other" ? "Other document" : me.forms[d.kind]?.label;
  const about = [kind, d.detail, asDate(d.date), full && d.source !== "upload" ? "from " + from[d.source] : null].filter(Boolean).join(", ");
  return el("li", {}, el("a", { class: "card", href: "#/doc/" + d.id },
    el("strong", {}, d.title), el("span", { class: "sum" }, d.total ? cash(d.total, d.currency) : ""),
    about ? el("small", {}, about) : null, look.length ? el("span", { class: "look" }, look) : null));
}

async function docs(quiet) {
  const mine = ++asked;
  clearTimeout(poll);
  const q = new URLSearchParams(Object.entries(filter).filter(([, v]) => v));
  const get = (status) => call(`documents?status=${status}&${q}`);
  const [wait, look, done, aside] = await Promise.all([get("queued,reading"), get("review,failed"), get("done"), showAside ? get("aside") : { documents: [] }]);
  if (mine !== asked || !me || !atDocs()) return;
  const sum = (...k) => k.reduce((a, b) => a + (look.counts[b] ?? 0), 0);
  const total = { reading: sum("queued", "reading"), review: sum("review", "failed"), done: sum("done") };
  const col = (key, title, empty, r) => el("section", { class: "stage at-" + key, "data-current": stage === key ? "" : undefined },
    el("header", {}, el("h2", {}, title), el("span", {}, total[key])),
    r.documents.length ? el("ul", {}, r.documents.map((d) => card(d, key === "review"))) : el("p", { class: "empty" }, filter.q || filter.kind ? "Nothing here fits your search." : empty),
    r.more ? el("p", { class: "quiet" }, "The newest 50 are shown. Use the search to find the others.") : null);
  const stages = el("div", { class: "stages" },
    col("reading", "Being read", "Nothing is waiting.", wait),
    col("review", "Needs a look", "All done. Nothing needs you now.", look),
    col("done", "Approved", "Approved documents appear here.", done));
  const pick = el("div", { class: "switch", role: "group", ariaLabel: "Show" }, [["reading", "Being read"], ["review", "Needs a look"], ["done", "Approved"]].map(([k, t]) =>
    el("button", { "aria-pressed": String(stage === k), onclick: (e) => {
      stage = k;
      for (const b of pick.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      for (const s of stages.children) s.toggleAttribute("data-current", s.classList.contains("at-" + k));
    } }, `${t} ${total[k]}`)));
  const put = sum("aside");
  const rest = el("div", { class: "stage rest", hidden: !put },
    el("div", {}, el("button", { class: "btn small", onclick: tryTo(async () => { showAside = !showAside; await docs(true); }) }, showAside ? "Hide what was put aside" : `Show what was put aside (${put})`)),
    aside.documents.length ? el("ul", {}, aside.documents.map((d) => card(d, true))) : null);
  const title = total.review ? `${total.review} ${total.review === 1 ? "document needs" : "documents need"} a look` : "Nothing needs a look";

  if (quiet && document.querySelector(".stages")) {
    const at = document.activeElement?.getAttribute?.("href");
    document.querySelector("h1").textContent = title;
    document.querySelector(".stages").replaceWith(stages);
    document.querySelector(".switch").replaceWith(pick);
    document.querySelector(".rest").replaceWith(rest);
    if (at) [...stages.querySelectorAll("a")].find((a) => a.getAttribute("href") === at)?.focus({ preventScroll: true });
  } else {
    let typing;
    const search = el("input", { type: "search", value: filter.q, oninput: (e) => { filter.q = e.target.value; clearTimeout(typing); typing = setTimeout(tryTo(() => docs(true)), 300); } });
    const kind = el("select", { onchange: tryTo(async (e) => { filter.kind = e.target.value; await docs(true); }) }, el("option", { value: "" }, "All"), Object.values(me.forms).map((f) => el("option", { value: f.kind }, f.label)));
    kind.value = filter.kind;
    frame("docs",
      ...me.broken.map((b) => el("p", { class: "trouble", role: "alert" }, b.message)),
      visitor() ? demo() : "",
      el("div", { class: "head" }, el("h1", {}, title), el("div", { class: "tools" }, el("label", {}, "Search", search), el("label", {}, "Type", kind), ...picker())),
      pick, stages, rest);
  }
  const again = () => docs(true).catch(() => { if (me) poll = setTimeout(again, 15000); });
  poll = setTimeout(again, total.reading ? 1500 : 20000);
}

function demo() {
  return el("div", { class: "demo" },
    el("p", {}, "This is a demo with a fictional company. Let Claude read a new document now, or add your own file. Please use no private papers. Your copy is deleted after three hours."),
    el("button", { class: "btn", onclick: tryTo(async () => { await call("sample", "POST", {}); stage = "reading"; tell("A new document arrived. Claude is reading."); await docs(true); }) }, "Read a sample"));
}

// One document

async function one(id) {
  clearTimeout(poll);
  const d = await call("documents/" + id);
  const text = d.has_file && d.name.toLowerCase().endsWith(".docx") ? await fetch(`api/documents/${id}/page/0`).then((r) => r.text()) : undefined;
  if (location.hash !== "#/doc/" + id) return;
  const form = me.forms[d.kind];
  const pages = () => text !== undefined ? { text } : Array.from({ length: d.has_file ? d.pages : 0 }, (_, n) => `api/documents/${id}/page/${n}`);
  const act = (what, kind) => tryTo(async () => {
    await call(`documents/${id}/act`, "POST", { do: what, kind });
    tell({ again: "Claude is reading it again.", aside: "Put aside.", back: "Taken back.", delete: "Deleted." }[what]);
    open = null;
    location.hash = "#/";
  });
  const readAs = (f) => `Read as ${f.kind === "invoice" ? "an" : "a"} ${f.kind === "cv" ? "CV" : f.label.toLowerCase()}`;
  const item = (label, onclick) => el("button", { type: "button", onclick }, label);
  const menu = el("details", { class: "more" }, el("summary", { class: "btn" }, "More"), el("div", {},
    d.has_file ? el("a", { href: `api/documents/${id}/file` }, "Download the original") : null,
    d.status === "done" && form ? el("a", { href: `api/export/${d.kind}?one=${id}` }, "Download as CSV") : null,
    d.has_file ? item("Read it again", act("again")) : null,
    d.has_file ? Object.values(me.forms).filter((f) => f.kind !== d.kind).map((f) => item(readAs(f), act("again", f.kind))) : null,
    d.status === "aside" ? item("Take it back", act("back")) : item("Put aside", act("aside")),
    ["aside", "failed"].includes(d.status) ? item("Delete for good", () => { if (confirm("Delete this document for good? This cannot be undone.")) act("delete")(); }) : null));
  menu.addEventListener("keydown", (e) => { if (e.key === "Escape") { menu.open = false; menu.querySelector("summary").focus(); } });

  const box = el("div"), when = new Date(d.added_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
  const twin = d.same_as ? [" ", el("a", { href: "#/doc/" + d.same_as.id }, `Open number ${d.same_as.id}`), ". If it is a copy, put it aside."] : [];
  const log = el("details", {}, el("summary", {}, "What happened with this document"),
    el("ol", { class: "log" }, d.history.map((h) => el("li", {}, `${new Date(h.at).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" })}, ${h.who}: ${h.what}`))));
  frame("docs",
    el("div", { class: "head" }, el("a", { href: "#/" }, "Back to all documents"), el("span", { class: "quiet" }, "Number " + d.id)),
    el("div", {}, el("h1", {}, `${form?.label ?? "Document"}: ${d.title}`), el("p", { class: "quiet" }, [d.name, d.sender ? "from " + d.sender : "", when].filter(Boolean).join(", "))),
    d.note ? el("p", { class: "note" }, d.note, twin) : "", box, log);

  if (form && ["review", "done"].includes(d.status)) {
    open = review(box, d, form, {
      pages, extra: [menu],
      check: async (fields) => (await call(`documents/${id}/check`, "POST", { fields })).issues,
      save: async (fields, done) => {
        const now = await call("documents/" + id, "PUT", { fields, done, version: d.version });
        open = null;
        tell(done ? "Approved." : "Saved.");
        location.hash = done && d.status === "review" && now.next ? "#/doc/" + now.next : "#/";
      },
    });
    return;
  }
  const busy = ["queued", "reading"].includes(d.status), shown = pages();
  const why = busy ? "Claude is reading this document." : d.status === "aside" ? "This document was put aside. It is in no list and in no file." : "This document was not put into any list. You can say what it is, or put it aside.";
  box.append(el("div", { class: "review" },
    el("div", { class: "sheet" }, shown.text !== undefined ? el("pre", { class: "words" }, shown.text) : shown.map((src) => el("div", { class: "page" }, el("img", { src, alt: d.name }))), d.has_file ? null : "There is no readable file."),
    el("div", { class: "down" }, el("p", { class: "calm" }, why), busy ? null : el("div", { class: "bar" }, menu))));
  if (busy) poll = setTimeout(route, 2000);
}

// Numbers and files

function svg(tag, props, ...kids) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) e.setAttribute(k, v);
  e.append(...kids);
  return e;
}

function columns(data, cur) {
  const W = 760, H = 260, left = 62, bottom = 28, top = 22, most = Math.max(...data.map((d) => d.total), 1);
  const size = 10 ** Math.floor(Math.log10(most / 4));
  const step = [1, 2, 2.5, 5, 10].map((x) => x * size).find((s) => most / s <= 4) ?? most;
  const roof = Math.ceil(most / step) * step, y = (v) => top + (H - top - bottom) * (1 - Math.max(v, 0) / roof);
  const slot = (W - left) / data.length, wide = Math.min(slot - 8, 64);
  const box = el("div", { class: "chart" }), tip = el("div", { class: "tip", hidden: true });
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": `Spending by month in ${cur}` });
  for (let v = 0; v <= roof + step / 2; v += step) {
    s.append(svg("line", { x1: left, x2: W, y1: y(v), y2: y(v), stroke: v ? "#e3e9e6" : "#8b9995" }), svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, v.toLocaleString("en-US")));
  }
  data.forEach((d, i) => {
    const x = left + slot * i + (slot - wide) / 2, h = y(0) - y(d.total), r = Math.min(4, h);
    const show = () => {
      tip.textContent = `${asMonth(d.month)}: ${cash(d.total, cur)}, ${d.documents} ${d.documents === 1 ? "document" : "documents"}`;
      tip.hidden = false;
      const k = s.clientWidth / W, half = tip.offsetWidth / 2;
      tip.style.left = Math.min(Math.max((x + wide / 2) * k + 16, half), box.clientWidth - half) + "px";
      tip.style.top = y(d.total) * k + 16 + "px";
    };
    const g = svg("g", { tabindex: 0, role: "img", "aria-label": `${asMonth(d.month)} ${cash(d.total, cur)}` },
      svg("rect", { class: "hit", x: left + slot * i + 1, y: top - 10, width: slot - 2, height: H - top - bottom + 10, fill: "transparent" }));
    if (h > 0) g.append(svg("path", { class: "col", d: `M${x} ${y(0)}v${r - h}q0 ${-r} ${r} ${-r}h${wide - 2 * r}q${r} 0 ${r} ${r}v${h - r}z` }));
    const [name, year] = asMonth(d.month).split(" ");
    g.append(svg("text", { x: x + wide / 2, y: H - 8, "text-anchor": "middle" }, i && name !== "Jan" && data.length > 6 ? name : `${name} ${year}`));
    for (const ev of ["pointerenter", "focus"]) g.addEventListener(ev, show);
    for (const ev of ["pointerleave", "blur"]) g.addEventListener(ev, () => { tip.hidden = true; });
    s.append(g);
  });
  box.append(s, tip);
  return box;
}

async function numbers() {
  clearTimeout(poll);
  const n = await call("numbers");
  if (location.hash !== "#/numbers") return;
  const sums = {};
  for (const r of n.money) sums[r.currency] = (sums[r.currency] ?? 0) + r.documents;
  const currencies = Object.keys(sums).sort((a, b) => sums[b] - sums[a]);
  const left = el("div"), right = el("div"), finance = "invoice" in me.forms;
  let cur = currencies[0], only = "";

  function draw() {
    const mine = n.money.filter((r) => r.currency === cur), by = new Map(), total = (rows) => rows.reduce((a, r) => a + r.total, 0);
    if (!mine.length) {
      left.replaceChildren(el("p", { class: "quiet" }, finance ? "Approve the first invoice or receipt, and the numbers appear here." : "You can download the candidates as a file."));
      return;
    }
    let [y, m] = mine.at(-1).month.split("-").map(Number);
    for (let i = 0; i < 12; i++) {  // the last twelve months, also the empty ones
      const k = `${y}-${String(m).padStart(2, "0")}`;
      by.set(k, { month: k, total: 0, documents: 0 });
      if (k <= mine[0].month) break;
      if (m === 1) { y--; m = 12; } else m--;
    }
    for (const r of mine) { const b = by.get(r.month); if (b) { b.total += r.total; b.documents += r.documents; } }
    const months = [...by.values()].reverse(), seen = mine.filter((r) => only ? r.month === only : by.has(r.month));
    const cats = [...Map.groupBy(seen, (r) => r.category)].map(([c, rows]) => [c, total(rows)]).sort((a, b) => b[1] - a[1]);
    const most = Math.max(...cats.map(([, v]) => v), 1);
    const pickCur = el("select", { onchange: (e) => { cur = e.target.value; only = ""; draw(); } }, currencies.map((c) => el("option", {}, c)));
    pickCur.value = cur;
    const pickMonth = el("select", { onchange: (e) => { only = e.target.value; draw(); } }, el("option", { value: "" }, "All months shown"), months.filter((x) => x.documents).map((x) => el("option", { value: x.month }, asMonth(x.month))));
    pickMonth.value = only;
    left.replaceChildren(
      el("div", { class: "tools" }, el("label", {}, "Currency", pickCur), el("label", {}, "Categories for", pickMonth)),
      el("section", { class: "block" }, el("h2", {}, "Spending by month"), columns(months, cur)),
      el("section", { class: "block" }, el("h2", {}, `Spending by category, ${only ? asMonth(only) : "all months shown"}`),
        el("div", { class: "bars" }, cats.flatMap(([c, v]) => { const bar = el("i"); bar.style.width = Math.max(v, 0) / most * 100 + "%"; return [el("span", {}, c), el("span", { class: "track" }, bar), el("b", {}, cash(v, cur))]; })),
        el("p", { class: "quiet" }, `Together ${cash(total(seen), cur)}. These are approved invoices and receipts, by the date on the document.`)),
      el("details", {}, el("summary", {}, "Show the months as a table"), el("table", { class: "plain" }, el("tr", {}, el("th", {}, "Month"), el("th", {}, "Documents"), el("th", {}, "Total")),
        months.map((x) => el("tr", {}, el("td", {}, asMonth(x.month)), el("td", {}, x.documents), el("td", {}, cash(x.total, cur)))))));
  }
  draw();

  const a = el("input", { type: "date" }), b = el("input", { type: "date" });
  const file = (what, title, about) => el("button", { class: "btn", onclick: tryTo(async () => {
    const r = await fetch(`api/export/${what}?from=${a.value}&to=${b.value}`);
    if (!r.ok) throw new Error((await r.json()).error);
    const url = URL.createObjectURL(await r.blob()), k = r.headers.get("x-documents");
    el("a", { href: url, download: decodeURIComponent(r.headers.get("content-disposition").split("''")[1]) }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    tell(`Ready. ${k} ${k === "1" ? "document is" : "documents are"} in this file.`);
  }) }, title, el("small", {}, about));
  const w = n.work, names = { invoice: "Invoices", receipt: "Receipts", cv: "Candidates", statement: "Bank transactions" };
  right.append(el("section", { class: "block" }, el("h2", {}, "Files to download"),
    ...(finance ? [el("div", { class: "tools" }, el("label", {}, "From", a), el("label", {}, "To", b))] : []),
    el("div", { class: "files" }, file("excel", "Excel workbook", "One tab for each type of document"),
      finance ? [file("bills", "Bills for QuickBooks", "CSV with the columns of the bill import"), file("bank", "Bank rows for QuickBooks", "CSV with date, description and amount")] : null,
      el("details", {}, el("summary", {}, "One type only, as CSV"), el("div", { class: "files" }, Object.values(me.forms).map((f) => file(f.kind, names[f.kind], "Opens in any spreadsheet")))))));
  if (finance && n.due.length) {
    right.append(el("section", { class: "block" }, el("h2", {}, "Bills due next"), el("table", { class: "plain" }, n.due.map((d) =>
      el("tr", {}, el("td", {}, el("a", { href: "#/doc/" + d.id }, d.supplier), el("br"), el("span", { class: "quiet" }, asDate(d.due_date))), el("td", {}, cash(d.total, d.currency)))))));
  }
  if (w.read) {
    const facts = [["Documents read", w.read], ["Approved without a person", w.automatic], ["Approved by a person", w.by_person], ["Usual reading time", w.seconds.toFixed(1) + " s"], ["Paid for AI reading", "$" + w.usd.toFixed(3)]];
    right.append(el("section", { class: "block" }, el("h2", {}, "Work done"), el("dl", { class: "facts" }, facts.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))))));
  }
  frame("numbers", el("div", { class: "head" }, el("h1", {}, finance ? "Where the money goes" : "Files")), el("div", { class: "split" }, left, right));
}

// Start

const route = tryTo(async () => {
  if (!me) { gate(); return; }
  open = null;
  const doc = location.hash.match(/^#\/doc\/(\d+)$/);
  window.scrollTo(0, 0);
  try {
    await (doc ? one(doc[1]) : location.hash === "#/numbers" ? numbers() : docs());
  } catch (e) {
    if (me) frame("docs", el("p", { class: "trouble" }, e.message), el("p", {}, el("a", { href: "#/", onclick: () => { if (atDocs()) route(); } }, "Back to all documents")));
  }
});

async function start() {
  me = await call("me");
  if (location.hash && !/^#\/(doc\/\d+|numbers)?$/.test(location.hash)) history.replaceState(null, "", "#/");
  await route();
}

let last = location.hash;
addEventListener("hashchange", () => {
  if (open?.dirty() && !confirm("Leave without saving your changes?")) { history.replaceState(null, "", last || "#/"); return; }
  last = location.hash;
  route();
});
addEventListener("beforeunload", (e) => { if (open?.dirty()) e.preventDefault(); });
addEventListener("dragover", (e) => { if (me && e.dataTransfer?.types.includes("Files")) { e.preventDefault(); document.body.classList.add("drop"); } });
addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop"); });
addEventListener("drop", (e) => { if (!e.dataTransfer?.files.length) return; e.preventDefault(); document.body.classList.remove("drop"); if (me) send([...e.dataTransfer.files]); });

const trouble = (e) => app.replaceChildren(el("main", {}, el("p", { class: "trouble" }, e.message)));
start().catch(async (e) => {
  if (e.status !== 401) { trouble(e); return; }
  // In the public demo every visitor gets an office of their own
  if (new URLSearchParams(location.search).has("demo")) await call("demo", "POST", {}).then(start).catch(trouble);
});
