const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

$("#theme").onclick = () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("theme", root.dataset.theme);
};

async function copy(text, button) {
  const label = button.textContent;
  try { await navigator.clipboard.writeText(text); button.textContent = "コピーしました"; }
  catch { button.textContent = "コピーできませんでした。手で選択してください"; }
  setTimeout(() => (button.textContent = label), 2500);
}

// 応募文を順番に作る。1件失敗しても残りを続ける
async function makeDrafts(urls) {
  const box = $("#progress"), bar = box.querySelector("progress"), msg = box.querySelector("p");
  $$("button").forEach((b) => (b.disabled = true));
  box.hidden = false;
  if (urls.length > 1) bar.max = urls.length;
  const errors = [], notices = [];
  for (const [i, url] of urls.entries()) {
    msg.textContent = urls.length > 1 ? `${urls.length}件中 ${i + 1}件目を作成しています` : "応募文を作成しています（AIの場合は1分ほどかかることがあります）";
    try {
      const r = await fetch(url, { method: "POST", headers: { Accept: "application/json" } });
      const d = await r.json();
      if (!r.ok) errors.push(d.error); else if (d.notice) notices.push(d.notice);
    } catch { errors.push("アプリに接続できません。起動しているか確認してください。"); }
    if (urls.length > 1) bar.value = i + 1;
  }
  $$("button").forEach((b) => (b.disabled = false));
  if (!errors.length && !notices.length) return location.reload();
  bar.hidden = true;
  msg.textContent = `${urls.length - errors.length}件を作成しました。` + (errors.length ? `${errors.length}件は失敗: ${errors[0]} ` : "") + (notices.length ? `${notices.length}件はルール方式に切り替えました: ${notices[0]} ` : "");
  const a = document.createElement("a");
  a.href = location.pathname + location.search; a.textContent = "表示を更新する";
  msg.append(a);
}
$$(".make").forEach((b) => (b.onclick = () => makeDrafts([b.dataset.url])));

const today = $("#bulk-today");
if (today) {
  const ids = today.dataset.ids.split(",").filter(Boolean);
  if (ids.length) today.onclick = () => makeDrafts(ids.map((i) => `/jobs/${i}/draft`)); else today.hidden = true;
}
const bulk = $("#bulk");
if (bulk) {
  const picks = $$(".pick:not(:disabled)");
  const sync = () => {
    const n = picks.filter((p) => p.checked).length;
    bulk.disabled = !n; bulk.textContent = n ? `選んだ${n}件の応募文を作る` : "選んだ案件の応募文を作る";
  };
  picks.forEach((p) => (p.onchange = sync));
  $("#all").onchange = (e) => { picks.forEach((p) => (p.checked = e.target.checked)); sync(); };
  bulk.onclick = () => makeDrafts(picks.filter((p) => p.checked).map((p) => `/jobs/${p.value}/draft`));
  sync();
}
$$("#filters select").forEach((s) => (s.onchange = () => s.form.submit()));

const body = $("#body");
if (body) {
  const open = () => body.value.match(/【要(?:確認|記入)[^】]*】/g) || [];
  const show = () => { const n = open().length; $("#left").textContent = `${body.value.length}文字。` + (n ? `未記入が${n}か所あります。` : "未記入はありません。"); };
  body.oninput = show; show();
  $("#copy").onclick = (e) => {
    const n = open().length;
    if (!n || confirm(`未記入の箇所が${n}か所残っています。このままコピーしますか？`)) copy(body.value, e.target);
  };
}
const prompt_ = $("#prompt");
if (prompt_) prompt_.onclick = async () => copy(await (await fetch(prompt_.dataset.url)).text(), prompt_);

const weights = $$(".weight");
if (weights.length) {
  const sum = () => { const t = weights.reduce((a, w) => a + Number(w.value), 0); $("#total").textContent = `現在の合計: ${t}点` + (t === 100 ? "" : "（100点にしてください）"); };
  weights.forEach((w) => (w.oninput = sum)); sum();
}
$$("form[data-confirm]").forEach((f) => (f.onsubmit = () => confirm(f.dataset.confirm)));
