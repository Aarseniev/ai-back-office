// The review screen: the document on one side, what was read on the other. Also used on the showcase page.

export function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e && k !== "list" && k !== "form") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}

let count = 0;

// api: pages() -> [url] or {text}, check(fields) -> issues, save(fields, done) -> new doc
export function review(root, doc, form, api) {
  const fields = structuredClone(doc.fields);
  fields.lines ??= [];
  let issues = doc.issues, timer = 0, round = 0, dirty = false;
  const boxes = new Map(), spots = new Map();
  const sheet = el("div", { class: "sheet", tabIndex: 0, role: "region", ariaLabel: "The document" });
  const error = el("p", { class: "err", role: "alert", hidden: true });
  const lead = el("p", { class: "lead", ariaLive: "polite" });
  const body = el("tbody");
  const pages = [];

  function draw(page) {
    for (const [name, place] of Object.entries(doc.places ?? {})) {
      if (place.page !== page.n) continue;
      const [x, y, w, h] = place.box;
      const s = el("span", { class: "spot" });
      Object.assign(s.style, { left: x - .4 + "%", top: y - .3 + "%", width: w + .8 + "%", height: h + .6 + "%" });
      s.hidden = !issues[name];
      spots.set(name, s);
      page.box.append(s);
    }
  }

  const shown = api.pages();
  if (shown.text !== undefined) sheet.append(el("pre", { class: "words" }, shown.text));
  else shown.forEach((src, n) => {
    const box = el("div", { class: "page" }, el("img", { src, alt: `Page ${n + 1} of ${doc.name}`, loading: n ? "lazy" : "eager" }));
    pages.push({ n, box });
    sheet.append(box);
    draw(pages[n]);
  });

  function point(name) {
    for (const [k, s] of spots) {
      s.classList.toggle("now", k === name);
      s.hidden = !(issues[k] || k === name);
    }
    const s = spots.get(name);
    if (!s) return;
    const a = sheet.getBoundingClientRect(), b = s.getBoundingClientRect();
    if (b.top < a.top + 30 || b.bottom > a.bottom - 30) sheet.scrollTop += b.top - a.top - a.height / 3;
  }

  function changed() {
    dirty = true;
    clearTimeout(timer);
    timer = setTimeout(look, 350);
  }

  async function look() {
    const mine = ++round;
    try {
      const found = await api.check(structuredClone(fields));
      if (mine === round) { issues = found; paint(); }
    } catch { /* the check runs again when saving */ }
  }

  function input(f, get, set, label) {
    const id = `f${++count}`, props = { id, onchange: (e) => { set(e.target.value); changed(); }, ariaLabel: label };
    if (f.type === "choice") {
      const list = form.choices.includes(get()) ? form.choices : [get(), ...form.choices];
      const s = el("select", props, list.map((c) => el("option", { value: c }, c || "Choose")));
      s.value = get();
      return s;
    }
    const type = f.type === "date" && (/^\d{4}-\d\d-\d\d$/.test(get()) || !get()) ? "date" : "text";
    const i = el(f.type === "list" ? "textarea" : "input", { ...props, oninput: (e) => { set(e.target.value); changed(); }, class: f.type === "money" || f.type === "number" ? "num" : undefined });
    if (f.type !== "list") i.type = type;
    if (f.type === "money" || f.type === "number") i.inputMode = "decimal";
    i.value = get();
    return i;
  }

  function field(f) {
    const i = input(f, () => fields[f.name] ?? "", (v) => { fields[f.name] = v; });
    const why = el("div", { id: i.id + "w" });
    i.setAttribute("aria-describedby", why.id);
    i.addEventListener("focus", () => point(f.name));
    const box = el("div", { class: "f" + (f.type === "list" || f.name === "supplier" ? " wide" : "") }, el("label", { htmlFor: i.id }, f.label), i, why);
    boxes.set(f.name, { box, i, why, f });
    return box;
  }

  function rows() {
    for (const k of [...boxes.keys()]) if (k.startsWith("lines.")) boxes.delete(k);
    body.replaceChildren(...fields.lines.flatMap((row, n) => {
      const why = el("td", { colSpan: form.lines.length + 1 }), line = el("tr", { hidden: true }, why);
      const cells = form.lines.map((f) => {
        const i = input(f, () => row[f.name] ?? "", (v) => { row[f.name] = v; }, `${f.label}, row ${n + 1}`);
        const td = el("td", { class: f.type === "choice" ? "choice" : f.name }, i);
        boxes.set(`lines.${n}.${f.name}`, { box: td, i, why, line, f });
        return td;
      });
      const gone = el("button", { type: "button", class: "btn small", ariaLabel: `Remove row ${n + 1}`, title: "Remove this row", onclick: () => { fields.lines.splice(n, 1); rows(); changed(); paint(); } }, "×");
      return [el("tr", {}, cells, el("td", { class: "gone" }, gone)), line];
    }));
  }

  function paint() {
    const names = Object.keys(issues);
    lead.textContent = names.length ? (names.length === 1 ? "One value needs your eyes. It is marked yellow." : `${names.length} values need your eyes. They are marked yellow.`) : "No doubts here. Every check passed.";
    for (const b of boxes.values()) { b.box.classList.remove("ask"); b.why.replaceChildren(); if (b.line) b.line.hidden = true; }
    for (const [name, list] of Object.entries(issues)) {
      const b = boxes.get(name);
      if (!b) continue;
      b.box.classList.add("ask");
      const label = b.line ? b.f.label + ": " : "";
      b.why.append(el("p", { class: "why" }, label + list.join(" ")));
      if (b.line) b.line.hidden = false;
      const other = doc.other?.[name];
      if (other && b.i.value !== other) {
        b.why.append(el("button", { type: "button", class: "btn small take", onclick: () => { b.i.value = other; b.i.dispatchEvent(new Event("change")); b.i.focus(); } }, `Use ${other}`));
      }
    }
    for (const [k, s] of spots) s.hidden = !(issues[k] || s.classList.contains("now"));
    general.hidden = !issues.lines;
    general.textContent = issues.lines?.join(" ") ?? "";
  }

  const general = el("p", { class: "calm mark", hidden: true });
  const buttons = el("div", { class: "bar" });

  async function save(done) {
    clearTimeout(timer);
    round++;
    error.hidden = true;
    buttons.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      await api.save(structuredClone(fields), done);
      dirty = false;
    } catch (e) {
      error.textContent = e.message;
      error.hidden = false;
      await look();
      [...boxes.values()].find((b) => b.box.classList.contains("ask"))?.i.focus();
    }
    buttons.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  }

  buttons.append(...[
    el("button", { type: "submit", class: "btn main" }, doc.status === "done" ? "Save changes" : "Approve"),
    doc.status === "done" ? null : el("button", { type: "button", class: "btn", onclick: () => save(false) }, "Save for later"),
    ...(api.extra ?? []), error].filter(Boolean));

  const f = el("form", { noValidate: true, onsubmit: (e) => { e.preventDefault(); save(true); } },
    lead,
    el("div", { class: "fields" }, form.fields.map(field)),
    el("h2", {}, form.lines_label), general,
    el("div", { class: "rows", tabIndex: 0, role: "region", ariaLabel: form.lines_label }, el("table", {}, el("thead", {}, el("tr", {}, form.lines.map((x) => el("th", { scope: "col", class: ["money", "number"].includes(x.type) ? "num" : undefined }, x.label)), el("th", {}))), body)),
    el("div", {}, el("button", { type: "button", class: "btn small", onclick: () => { fields.lines.push(Object.fromEntries(form.lines.map((x) => [x.name, ""]))); rows(); paint(); boxes.get(`lines.${fields.lines.length - 1}.${form.lines[0].name}`).i.focus(); } }, "Add a row")),
    buttons);
  rows();
  paint();
  root.replaceChildren(el("div", { class: "review" }, sheet, f));
  return { dirty: () => dirty, focusFirst: () => [...boxes.values()].find((b) => b.box.classList.contains("ask"))?.i.focus({ preventScroll: true }) };
}
