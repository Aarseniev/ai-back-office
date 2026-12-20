// The review screen of the office with recorded readings. The sums are checked again here while you type.
import { el, review } from "./review.js";

const picks = [
  ["wrong-total.pdf", "Invoice, PDF", "The supplier added this up wrong."],
  ["invoice-10.jpg", "Faded photo", "A coffee ring, a fold and a shadow. Claude read it twice and got two answers for some values."],
  ["note-with-orders.pdf", "Invoice with a trick", "Look at the bottom: someone tried to give the AI an order. It changed nothing."],
  ["statement-01.pdf", "Bank statement", "Each row gets a category. The balance after every row has to fit."],
  ["invoice-sent-again.jpg", "Invoice sent twice", "This is a photo of an invoice that came as a PDF before. The office links the two, so you don't pay twice."],
];
const $ = (id) => document.getElementById(id);
const { forms, documents } = await (await fetch("recorded.json")).json();
const num = (v) => { const n = parseFloat(String(v ?? "").replace(/,/g, "")); return Number.isFinite(n) ? n : null; };
const near = (a, b) => Math.abs(a - b) < .015;

function sums(doc, f) {
  const out = {}, add = (k, why) => (out[k] ??= []).push(why), get = (k) => num(f[k]) ?? 0;
  if (doc.kind === "statement") {
    let run = num(f.opening);
    f.lines.forEach((r, i) => {
      const a = num(r.amount), b = num(r.balance);
      if (a === null) return add(`lines.${i}.amount`, "This row has no amount.");
      run += a;
      if (b !== null && !near(run, b)) { add(`lines.${i}.amount`, `The balance after this row should be ${run.toFixed(2)}, the document says ${b.toFixed(2)}.`); run = b; }
    });
    const all = f.lines.reduce((s, r) => s + (num(r.amount) ?? 0), num(f.opening) ?? 0);
    if (!near(all, get("closing"))) add("closing", `Opening balance and all rows add up to ${all.toFixed(2)}, the document says ${get("closing").toFixed(2)}.`);
    return out;
  }
  f.lines.forEach((r, i) => {
    const q = num(r.quantity), p = num(r.unit_price), a = num(r.amount);
    if (a === null) add(`lines.${i}.amount`, "This row has no amount.");
    else if (q !== null && p !== null && Math.abs(q * p - a) > .01 + Math.abs(q) * .005 + 1e-9) add(`lines.${i}.amount`, `${q} x ${r.unit_price} is ${(q * p).toFixed(2)}, not ${r.amount}.`);
  });
  const total = num(f.total), items = f.lines.reduce((s, r) => s + (num(r.amount) ?? 0), 0), sub = num(f.subtotal) ?? items;
  const net = sub + get("shipping") + get("tip") - get("discount"), all = net + get("tax");
  if (total === null) add("total", "Missing.");
  else if (!near(all, total) && !near(net, total)) add("total", `The parts add up to ${all.toFixed(2)}, the document says ${total.toFixed(2)}.`);
  if (f.lines.length && ![sub, sub - get("discount"), sub + get("tax"), total ?? NaN].some((s) => near(items, s))) add("subtotal", `The items add up to ${items.toFixed(2)}, the document says ${sub.toFixed(2)}.`);
  return out;
}

const at = (f, name) => name.split(".").reduce((o, k) => o?.[k], f);
function check(doc, f) {
  const out = sums(doc, f), touched = JSON.stringify(f) !== JSON.stringify(doc.fields);
  for (const [name, list] of Object.entries(doc.issues)) {
    if (name === "lines" ? touched : at(f, name) !== at(doc.fields, name)) continue;  // a person has looked at it
    const kept = list.filter((w) => /^(A second|Hard to read|Missing)/.test(w));
    if (kept.length) out[name] = [...(out[name] ?? []), ...kept];
  }
  return out;
}

const booked = new Map();
function sheet(fresh) {
  const rows = [...booked].flatMap(([name, { doc, f }]) => (doc.kind === "statement" ? f.lines.map((r) => [r.date, r.description, "", r.category, r.amount, f.currency]) : [[f.date, f.supplier, f.number, f.category, f.total, f.currency]])
    .map((r) => el("tr", { class: name === fresh ? "new" : undefined }, r.slice(0, 4).map((v) => el("td", {}, v ?? "")), el("td", { class: "num" }, `${r[4]} ${r[5]}`))));
  $("rows").replaceChildren(...(rows.length ? rows : [el("tr", {}, el("td", { class: "none", colSpan: 5 }, "Empty so far. Approve a document and its row appears here."))]));
}

function open([name, , about]) {
  const doc = documents.find((d) => d.name === name);
  for (const b of $("picks").children) b.setAttribute("aria-pressed", b.dataset.name === name);
  const box = el("div"), twice = name === "invoice-sent-again.jpg";
  $("desk").replaceChildren(el("p", { class: "note" }, about), box);
  review(box, doc, { ...forms[doc.kind], choices: forms[doc.kind].choices }, {
    pages: () => Array.from({ length: doc.pages }, (_, n) => `docs/${name.split(".")[0]}-${n}.jpg`),
    check: async (f) => check(doc, f),
    save: async (f, done) => {
      if (!done) return;
      const left = Object.keys(sums(doc, f));
      booked.set(name, { doc, f });
      sheet(name);
      $("desk").querySelector(".note").textContent = left.length ? "Approved as it is. You decide, the office only points." : twice ? "Approved. In real life you would press Put aside here, because the first copy is already booked." : "Approved. The new row is in the spreadsheet below.";
      $("out").scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    },
  });
  [...box.querySelectorAll(".bar .btn")].filter((b) => b.textContent === "Save for later").forEach((b) => b.remove());
  box.querySelectorAll(".btn.main").forEach((b) => { b.textContent = "Approve"; });
}

$("picks").append(...picks.map((p) => el("button", { type: "button", "data-name": p[0], onclick: () => open(p) }, p[1])));
open(picks[0]);
sheet();
window.recorded = { documents, check };
