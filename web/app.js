"use strict";

const $ = (id) => document.getElementById(id);
const PAGE_SIZE = 50;
const API_BASE = "/api";

let me = null;
let categories = [];
let cashRegisters = [];
let members = [];
let tags = [];
let records = [];
let balances = [];
let categoryCounts = new Map();
let categorySummaries = new Map();
let selected = new Set();
let currentPage = 1;
let totalLoaded = 0;
let filters = {};
let editingId = null;
let editingOriginal = null;
let selectedCategoryId = null;
let selectedCategory = null;
let selectedStatsPeople = new Set();
let expandedCategories = new Set();
let categorySearchTerms = [];
let preparedRecords = [];
let editingPreparedIndex = null;
let categoryPickerType = null;
let categoryPickerTarget = "entry";
let pendingDeleteIds = [];

const money = (n) => new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(n || 0)).replace(/,/g, " ");
console.log("Money formatter test:", money(388679));
console.log("Loaded app version: decimals-test-1");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const amountOf = r => Number(r.income ?? r.outcome ?? 0);
const kindOf = r => r.income !== null && r.income !== undefined ? "income" : "outcome";
const dateISO = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
const dateLabel = value => value ? new Date(`${value}T00:00:00`).toLocaleDateString("en-US",{month:"short",day:"2-digit",year:"numeric"}) : "—";
const tagsOf = r => (r.tags || []).map(t => typeof t === "string" ? t : t.name);
const categoryName = id => categories.find(c => Number(c.id) === Number(id))?.name || "Unknown category";
const registerName = id => cashRegisters.find(c => Number(c.id) === Number(id))?.name || "Unknown register";

function telegramInitData() {
  return window.Telegram?.WebApp?.initData || "";
}
async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Telegram-Init-Data", telegramInitData());
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers });
  const raw = await response.text();
  let data = null;
  try { data = raw ? JSON.parse(raw) : null; } catch { data = raw; }
  if (!response.ok) {
    const detail = data?.detail || data?.message || `Request failed (${response.status})`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}
function showError(message, target = "form-message") {
  const el = $(target);
  if (el) el.textContent = message;
  else alert(message);
}
function setBusy(button, busy, label) {
  if (!button) return;
  button.disabled = busy;
  if (busy) { button.dataset.originalText = button.textContent; button.textContent = label || "Please wait…"; }
  else if (button.dataset.originalText) { button.textContent = button.dataset.originalText; delete button.dataset.originalText; }
}
function navigate(page) {
  document.querySelectorAll(".page").forEach(p => p.classList.add("hidden"));
  $(`page-${page}`).classList.remove("hidden");
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.page === page));
  if (page === "register") loadRecords();
  if (page === "stats") loadStats();
  if (page === "balances") loadBalances();
  if (page === "categories") renderCategories();
  if (page === "tags") loadTags();
}
document.querySelectorAll(".nav-btn").forEach(b => b.addEventListener("click", () => navigate(b.dataset.page)));

function selectedPeriod() {
  const now = new Date();
  const v = $("stats-period").value;
  if (v === "month") return { start_date: dateISO(new Date(now.getFullYear(), now.getMonth(), 1)), end_date: dateISO(now) };
  if (v === "last-month") return { start_date: dateISO(new Date(now.getFullYear(), now.getMonth()-1, 1)), end_date: dateISO(new Date(now.getFullYear(), now.getMonth(), 0)) };
  if (v === "year") return { start_date: `${now.getFullYear()}-01-01`, end_date: dateISO(now) };
  return {};
}
function queryString(obj) {
  const p = new URLSearchParams();
  Object.entries(obj).forEach(([k,v]) => {
    if (v === undefined || v === null || v === "") return;
    if (Array.isArray(v)) v.forEach(x => p.append(k, x));
    else p.set(k, v);
  });
  return p.toString();
}

async function initialize() {

  const tg = window.Telegram?.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  if (!telegramInitData()) {
    $("connection-status").textContent = "Open inside Telegram";
    $("profile-name").textContent = "Telegram required";
    showError("Open this Mini App from its Telegram bot. Authentication data is not available.", "connection-status");
    return;
  }
  try {
    const [user, regs, cats, people] = await Promise.all([
      api("/me"), api("/cash-registers"), api("/categories"), api("/members")
    ]);
    me = user; cashRegisters = regs; categories = cats; members = people;
    $("profile-name").textContent = me.fullname || "Household member";
    $("profile-avatar").textContent = (me.fullname || "?").trim().charAt(0).toUpperCase();
    $("connection-status").textContent = "Connected";
    $("cash-register").innerHTML = cashRegisters.map(r => `<option value="${r.id}">${esc(r.name)} · ${esc(r.currency_code)}</option>`).join("") || '<option value="">No active cash registers</option>';
    $("f-register").innerHTML = '<option value="">All registers</option>' + cashRegisters.map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join("");
    $("f-category").innerHTML = '<option value="">All categories</option>' + categories.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
    $("f-person").innerHTML = '<option value="">All people</option>' + members.map(m => `<option value="${m.id}">${esc(m.fullname)}</option>`).join("");
    renderStatsPeople();
    await Promise.all([loadRecords(), loadBalances(), loadTags(), loadCategoryCounts()]);
    renderCategories();
  } catch (err) {
    $("connection-status").textContent = "Connection failed";
    showError(err.message, "connection-status");
  }
}

function recordCard(r) {
  const kind = kindOf(r), amount = amountOf(r), id = Number(r.id);
  const time = r.expense_time ? String(r.expense_time).slice(0,5) : "";
  const tagText = tagsOf(r).map(t => `<span class="record-tag">#${esc(t)}</span>`).join("");
  return `<div class="record-row ${selected.has(id)?"selected":""}" data-id="${id}">
    <input class="record-check" type="checkbox" aria-label="Select record ${id}" data-select="${id}" ${selected.has(id)?"checked":""}>
    <div class="record-main">
      <div class="record-title-line"><strong>${esc(r.reason)}</strong><span class="record-source" title="${r.source==="receipt"?"Receipt":"Manual"}">${r.source==="receipt"?"🧾":"✍️"}</span></div>
      <div class="record-meta"><span>#${id}</span><span>${dateLabel(r.expense_date)}${time?` · ${esc(time)}`:""}</span><span>${esc(r.cash_register_name)}</span><span>${esc(r.category_name || "Category unavailable")}</span><span>${esc(r.created_by_name || "Unknown user")}</span></div>
      <div class="record-tags">${tagText}</div>
      ${r.quantity != null ? `<div class="record-quantity">${esc(r.quantity)} ${esc(r.unit || "")}${r.unit_price != null ? ` · ${money(r.unit_price)} / unit` : ""}</div>` : ""}
    </div>
    <strong class="record-amount ${kind==="income"?"positive":"negative"}">${kind==="income"?"+":"−"}${money(amount)} ${esc(r.currency_code || "UZS")}</strong>
  </div>`;
}
async function loadRecords() {
  const params = { limit: 500, offset: 0 };
  if (filters.kind) params.kind = filters.kind;
  if (filters.from) params.start_date = filters.from;
  if (filters.to) params.end_date = filters.to;
  if (filters.description) params.search = filters.description;
  if (filters.register) params.cash_register_id = filters.register;
  if (filters.category) params.category_id = filters.category;
  if (filters.person) params.created_by = filters.person;
  if (filters.source) params.source = filters.source;
  if (filters.tagId) params.tag_id = filters.tagId;
  if (filters.amountFrom) params.min_amount = filters.amountFrom;
  if (filters.amountTo) params.max_amount = filters.amountTo;
  try {
    const data = await api(`/expenses?${queryString(params)}`);
    records = data.filter(r => {
      const time = String(r.expense_time || "").slice(0,5);
      const amount = amountOf(r);
      if (filters.id && !String(r.id).includes(filters.id)) return false;
      if (filters.timeFrom && time < filters.timeFrom) return false;
      if (filters.timeTo && time > filters.timeTo) return false;
      if (filters.unitPrice && !(Number(r.unit_price) >= Number(filters.unitPrice))) return false;
      if (filters.quantity && !(Number(r.quantity) >= Number(filters.quantity))) return false;
      if (filters.tag && !tagsOf(r).some(t => t.toLowerCase().includes(filters.tag.toLowerCase()))) return false;
      return true;
    });
    totalLoaded = records.length;
    selected.clear(); currentPage = 1; renderRecords();
  } catch (err) { showError(err.message, "result-count"); }
}
function renderRecords() {
  const pages = Math.max(1, Math.ceil(records.length / PAGE_SIZE));
  currentPage = Math.min(currentPage, pages);
  const shown = records.slice((currentPage-1)*PAGE_SIZE, currentPage*PAGE_SIZE);
  $("record-list").innerHTML = shown.map(recordCard).join("");
  $("empty-state").classList.toggle("hidden", records.length > 0);
  $("result-count").textContent = `Showing ${shown.length} of ${records.length} loaded records (up to 500)`;
  $("selected-count").textContent = `${selected.size} selected`;
  $("edit-selected").disabled = selected.size !== 1;
  $("delete-selected").disabled === (selected.size === 0);
  $("delete-selected").disabled = selected.size === 0;
  $("prev-page").disabled = currentPage <= 1;
  $("next-page").disabled = currentPage >= pages;
  $("page-numbers").innerHTML = `<span>${currentPage} / ${pages}</span>`;
  updateListSummary();
}
function updateListSummary() {
  const income = records.reduce((s,r) => s + Number(r.income || 0), 0);
  const outcome = records.reduce((s,r) => s + Number(r.outcome || 0), 0);
  $("income-total").textContent = money(income);
  $("expense-total").textContent = money(outcome);
  $("balance-total").textContent = money(income-outcome);
}
$("record-list").addEventListener("change", e => {
  const id = Number(e.target.dataset.select);
  if (!id) return;
  e.target.checked ? selected.add(id) : selected.delete(id);
  renderRecords();
});
$("prev-page").onclick = () => { currentPage--; renderRecords(); };
$("next-page").onclick = () => { currentPage++; renderRecords(); };

function openModal(id) { $(id).classList.remove("hidden"); }
function closeModal(id) { $(id).classList.add("hidden"); }
document.querySelectorAll("[data-close]").forEach(b => b.addEventListener("click", () => closeModal(b.dataset.close)));
document.querySelectorAll(".modal-backdrop").forEach(m => m.addEventListener("click", e => { if (e.target === m) closeModal(m.id); }));

$("open-filters").onclick = () => openModal("filter-modal");
$("clear-filters").onclick = async () => { filters = {}; clearFilterFields(); $("filter-indicator").textContent = ""; await loadRecords(); };
function clearFilterFields() {
  ["f-id","f-kind","f-from","f-to","f-time-from","f-time-to","f-amount-from","f-amount-to","f-description","f-register","f-category","f-tag","f-source","f-unit-price","f-quantity","f-person"].forEach(id => { if ($(id)) $(id).value = ""; });
}
$("reset-filter-form").onclick = clearFilterFields;
$("apply-filters").onclick = async () => {
  filters = {
    id:$("f-id").value.trim(), kind:$("f-kind").value, from:$("f-from").value, to:$("f-to").value,
    timeFrom:$("f-time-from").value, timeTo:$("f-time-to").value, amountFrom:$("f-amount-from").value,
    amountTo:$("f-amount-to").value, description:$("f-description").value.trim(), register:$("f-register").value,
    category:$("f-category").value, tag:$("f-tag").value.trim(), source:$("f-source").value,
    unitPrice:$("f-unit-price").value, quantity:$("f-quantity").value, person:$("f-person").value
  };
  $("filter-indicator").textContent = Object.values(filters).some(Boolean) ? "•" : "";
  closeModal("filter-modal"); await loadRecords();
};

function parseAmount(v) {
  const n = Number(String(v ?? "").replace(/\s/g,"").replace(/,/g,""));
  return Number.isFinite(n) ? n : NaN;
}
function formatAmount(v) { return Number(v || 0).toLocaleString("en-US",{maximumFractionDigits:4}); }
function activeKind() { return $("kind").value; }
function activeAmount() { return parseAmount(activeKind()==="income" ? $("income-amount").value : $("expense-amount").value); }
function setKind(kind) {
  $("kind").value = kind;
  $("expense-amount").classList.toggle("filled", kind === "outcome");
  $("income-amount").classList.toggle("filled", kind === "income");
  $("expense-amount").classList.toggle("active", kind === "outcome");
  $("income-amount").classList.toggle("active", kind === "income");
  if (selectedCategory && selectedCategory.type !== kind) clearSelectedCategory();
  updateQuantity();
}
function attachAmountInput(id, kind) {
  $(id).addEventListener("focus", () => setKind(kind));
  $(id).addEventListener("input", () => { if ($(id).value.trim()) setKind(kind); updateQuantity(); });
  $(id).addEventListener("blur", () => { const n = parseAmount($(id).value); if (Number.isFinite(n) && n > 0) $(id).value = formatAmount(n); });
}
attachAmountInput("expense-amount","outcome");
attachAmountInput("income-amount","income");
$("unit-price").addEventListener("input", updateQuantity);
$("unit-price").addEventListener("blur", () => { const n=parseAmount($("unit-price").value); if(Number.isFinite(n)&&n>0)$("unit-price").value=formatAmount(n); });
function updateQuantity() {
  const amount = activeAmount(), price = parseAmount($("unit-price").value);
  $("calculated-quantity").value = Number.isFinite(amount) && Number.isFinite(price) && amount > 0 && price > 0 ? (amount/price).toFixed(4).replace(/0+$/,"").replace(/\.$/,"") : "";
}
function clearSelectedCategory() {
  selectedCategoryId = null; selectedCategory = null;
  $("choose-category").textContent = "Choose category";
  $("clear-category").classList.add("hidden");
}
function setSelectedCategory(cat) {
  selectedCategoryId = Number(cat.id); selectedCategory = cat;
  $("choose-category").textContent = `${cat.name} · ${cat.type==="income"?"Income":"Expense"}`;
  $("clear-category").classList.remove("hidden");
  $("category-required-message").textContent = "";
}
$("choose-category").onclick = () => {
  const kind = activeKind();
  if (!kind) { showError("Enter an income or expense amount first."); return; }
  openCategoryPicker(kind, "entry");
};
$("clear-category").onclick = clearSelectedCategory;
function categoryChildren(parentId) {
  return categories.filter(c => (c.parent_category_id ?? null) === (parentId ?? null))
    .sort((a,b) => a.name.localeCompare(b.name,undefined,{sensitivity:"base"}));
}
function openCategoryPicker(kind, target="entry") {
  categoryPickerType = kind; categoryPickerTarget = target;
  $("category-picker-title").textContent = `Choose ${kind==="income"?"income":"expense"} category`;
  $("category-picker-search").value = "";
  renderCategoryPicker();
  openModal("category-picker-modal");
}
function renderCategoryPicker() {
  const term = $("category-picker-search").value.trim().toLowerCase();
  const matching = categories.filter(c => c.type === categoryPickerType && (!term || c.name.toLowerCase().includes(term)));
  $("category-picker-list").innerHTML = matching.sort((a,b)=>a.name.localeCompare(b.name)).map(c =>
    `<button type="button" class="category-picker-option" data-pick-category="${c.id}"><span>${esc(c.name)}</span><small>${c.parent_category_id ? "Subcategory" : "Main category"}</small></button>`
  ).join("") || '<div class="category-empty">No matching categories. You can create one.</div>';
}
$("category-picker-search").addEventListener("input", renderCategoryPicker);
$("category-picker-list").addEventListener("click", e => {
  const b = e.target.closest("[data-pick-category]"); if (!b) return;
  const cat = categories.find(c => Number(c.id) === Number(b.dataset.pickCategory));
  if (categoryPickerTarget === "entry") setSelectedCategory(cat);
  closeModal("category-picker-modal");
});
$("picker-create-category").onclick = () => {
  $("simple-title").textContent = "Create category";
  $("simple-name").value = $("category-picker-search").value.trim();
  $("simple-type").value = categoryPickerType;
  $("simple-type").disabled = true;
  $("simple-parent").innerHTML = '<option value="">Root category</option>' + categories.filter(c=>c.type===categoryPickerType).map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join("");
  $("simple-parent").value = "";
  closeModal("category-picker-modal");
  openModal("simple-modal");
  $("simple-mode-hint")?.remove();
};
$("simple-parent").addEventListener("change", () => {
  const parent = categories.find(c => Number(c.id) === Number($("simple-parent").value));
  if (parent) { $("simple-type").value = parent.type; $("simple-type").disabled = true; }
  else $("simple-type").disabled = categoryPickerTarget === "entry";
});

let simpleMode = "category";
$("add-category").onclick = () => {
  simpleMode = "category"; categoryPickerTarget = "manage"; categoryPickerType = $("category-type-filter").value || "outcome";
  $("simple-title").textContent = "Add category"; $("simple-name").value = ""; $("simple-type").disabled = false;
  $("simple-type").value = categoryPickerType;
  $("simple-parent").innerHTML = '<option value="">Root category</option>' + categories.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join("");
  openModal("simple-modal");
};
$("simple-save").onclick = async () => {
  const name = $("simple-name").value.trim();
  if (!name) { showError("Enter a category name.", "simple-title"); return; }
  const parentId = $("simple-parent").value ? Number($("simple-parent").value) : null;
  const type = parentId ? categories.find(c=>Number(c.id)===parentId)?.type : $("simple-type").value;
  const button = $("simple-save"); setBusy(button,true,"Saving…");
  try {
    const cat = await api("/categories", {method:"POST",body:JSON.stringify({name,type,parent_category_id:parentId})});
    categories.push(cat); categories.sort((a,b)=>a.name.localeCompare(b.name));
    await loadCategoryCounts();
    refreshCategorySelects(); renderCategories();
    if (categoryPickerTarget === "entry") setSelectedCategory(cat);
    closeModal("simple-modal");
  } catch (err) { alert(err.message); }
  finally { setBusy(button,false); }
};
function refreshCategorySelects() {
  $("f-category").innerHTML = '<option value="">All categories</option>' + categories.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join("");
}
$("ai-suggest-btn").onclick = async () => {
  const reason = $("reason").value.trim(), kind = activeKind();
  if (!reason || !kind) { showError("Enter a description and amount first.", "category-ai-message"); return; }
  const btn = $("ai-suggest-btn"); setBusy(btn,true,"Thinking…");
  try {
    const result = await api("/categories/suggest", {method:"POST",body:JSON.stringify({reason,type:kind})});
    if (result.category_id) {
      const cat = categories.find(c=>Number(c.id)===Number(result.category_id));
      if (cat) setSelectedCategory(cat);
    } else {
      clearSelectedCategory();
      $("category-ai-message").textContent = result.category_name
        ? `AI suggests "${result.category_name}". Create or choose a category.`
        : "No reliable category found. Please choose or create one.";
    }
    if (result.unit && !$("unit").value) $("unit").value = result.unit;
    $("category-ai-message").textContent = `${result.category_source==="history"?"History":"AI"}: ${result.reason || "Suggestion completed."}${result.unit?` · Unit: ${result.unit}`:""}`;
  } catch (err) { $("category-ai-message").textContent = err.message; }
  finally { setBusy(btn,false); }
};

function parseTags(text) {
  return [...new Set(String(text||"").split(/[,;]+/).map(x=>x.trim()).filter(Boolean).map(x=>x.slice(0,50)))];
}
function resetEditor() {
  editingId = null; editingOriginal = null; selectedCategoryId = null; selectedCategory = null;
  $("expense-form").reset(); $("kind").value = "";
  $("editor-title").textContent = "New record";
  $("add-prepared").textContent = "＋ Add another record";
  $("cancel-edit").classList.add("hidden");
  $("category-ai-message").textContent = "";
  $("receipt-message").textContent = "";
  $("calculated-quantity").value = "";
  clearSelectedCategory();
}
function expensePayload() {
  const kind = activeKind(), amount = activeAmount(), reason = $("reason").value.trim();
  if (!kind || !Number.isFinite(amount) || amount < 0 || (kind==="outcome" && amount<=0)) throw new Error("Enter a valid income or expense amount.");
  if (!reason) throw new Error("Enter a description.");
  if (!selectedCategoryId) throw new Error("Select a category before continuing.");
  const cashId = Number($("cash-register").value);
  if (!cashId) throw new Error("Select a cash register.");
  const priceText = $("unit-price").value.trim(), price = priceText ? parseAmount(priceText) : null;
  if (priceText && (!Number.isFinite(price) || price <= 0)) throw new Error("Unit price must be greater than zero.");
  const full = {
    income: kind==="income" ? amount : null,
    outcome: kind==="outcome" ? amount : null,
    reason,
    tags: parseTags($("tag").value),
    unit: $("unit").value || null,
    unit_price: price,
    cash_register_id: cashId,
    category_id: selectedCategoryId,
    source: $("receipt-file").dataset.receiptSource || "manual"
  };
  if (!editingId) return full;

  // Send only changed fields so unchanged inactive categories remain valid,
  // omitted tags stay untouched, and the backend can distinguish null from omission.
  const patch = {};
  const original = editingOriginal || {};
  for (const key of ["income", "outcome", "reason", "unit", "unit_price", "cash_register_id", "source"]) {
    const oldValue = original[key] ?? null;
    const newValue = full[key] ?? null;
    if (String(oldValue) !== String(newValue)) patch[key] = full[key];
  }
  if (Number(original.category_id) !== Number(full.category_id)) patch.category_id = full.category_id;
  if ("unit_price" in patch && full.unit_price === null) patch.quantity = null;
  const oldTags = (original.tags || []).slice().sort().join("\u0000");
  const newTags = full.tags.slice().sort().join("\u0000");
  if (oldTags !== newTags) patch.tags = full.tags;
  return patch;
}
$("expense-form").addEventListener("submit", e => {
  e.preventDefault();
  try {
    const payload = expensePayload();
    if (editingId) updateRecord(payload);
    else if (editingPreparedIndex !== null) {
      preparedRecords[editingPreparedIndex] = payload;
      editingPreparedIndex = null; renderPrepared(); resetEditor();
    } else { preparedRecords.push(payload); renderPrepared(); resetEditor(); }
  } catch (err) { showError(err.message); }
});
function renderPrepared() {
  $("prepared-section").classList.toggle("hidden", preparedRecords.length===0);
  $("prepared-count").textContent = `${preparedRecords.length} record${preparedRecords.length===1?"":"s"}`;
  const income = preparedRecords.reduce((s,r)=>s+Number(r.income||0),0);
  const outcome = preparedRecords.reduce((s,r)=>s+Number(r.outcome||0),0);
  $("prepared-income").textContent = money(income); $("prepared-outcome").textContent = money(outcome);
  $("prepared-list").innerHTML = preparedRecords.map((r,i)=>`<div class="prepared-row"><div><strong>${esc(r.reason)}</strong><small>${esc(categoryName(r.category_id))} · ${esc(registerName(r.cash_register_id))}</small></div><strong class="${r.income!==null?"positive":"negative"}">${money(r.income??r.outcome)}</strong><button type="button" data-prepared-edit="${i}" class="icon-btn">✎</button><button type="button" data-prepared-remove="${i}" class="icon-btn">×</button></div>`).join("");
}
$("prepared-list").addEventListener("click", e => {
  const edit=e.target.closest("[data-prepared-edit]"), del=e.target.closest("[data-prepared-remove]");
  if(del){preparedRecords.splice(Number(del.dataset.preparedRemove),1);renderPrepared();}
  if(edit){const i=Number(edit.dataset.preparedEdit),r=preparedRecords[i];editingPreparedIndex=i;fillEditor(r);$("editor-title").textContent="Edit prepared record";$("add-prepared").textContent="Update prepared record";$("cancel-edit").classList.remove("hidden");}
});
function fillEditor(r) {
  $("expense-amount").value=r.outcome!=null?formatAmount(r.outcome):""; $("income-amount").value=r.income!=null?formatAmount(r.income):"";
  setKind(r.income!=null?"income":"outcome");
  $("reason").value=r.reason; $("tag").value=(r.tags||[]).join(", ");
  $("cash-register").value=String(r.cash_register_id);
  $("unit-price").value=r.unit_price!=null?formatAmount(r.unit_price):"";
  $("unit").value=r.unit||"";
  if (r.source === "receipt") $("receipt-file").dataset.receiptSource = "receipt";
  else delete $("receipt-file").dataset.receiptSource;
  const cat=categories.find(c=>Number(c.id)===Number(r.category_id)) || (r.category_id ? {id:r.category_id,name:r.category_name||"Existing category",type:r.category_type|| (r.income!=null?"income":"outcome")} : null);
  if(cat)setSelectedCategory(cat);
  updateQuantity();
}
$("cancel-edit").onclick = () => { if(editingPreparedIndex!==null){editingPreparedIndex=null;resetEditor();} else resetEditor(); };
$("save-all").onclick = async () => {
  if(!preparedRecords.length || editingPreparedIndex!==null)return;
  const btn=$("save-all");setBusy(btn,true,"Saving…");
  try {
    await api("/expenses/batch",{method:"POST",body:JSON.stringify(preparedRecords)});
    preparedRecords=[];renderPrepared();resetEditor();$("batch-message").textContent="Records saved successfully.";
    await Promise.all([loadRecords(),loadBalances(),loadTags(),loadCategoryCounts()]);
    navigate("register");
  } catch(err) { $("batch-message").textContent=err.message; }
  finally {setBusy(btn,false);}
};
async function updateRecord(payload) {
  const btn=$("add-prepared");setBusy(btn,true,"Updating…");
  try {
    await api(`/expenses/${editingId}`,{method:"PUT",body:JSON.stringify(payload)});
    resetEditor();await Promise.all([loadRecords(),loadBalances(),loadTags(),loadCategoryCounts()]);navigate("register");
  } catch(err) {showError(err.message);}
  finally {setBusy(btn,false);}
}
$("edit-selected").onclick = () => {
  if(selected.size!==1)return;
  const r=records.find(x=>Number(x.id)===[...selected][0]); if(!r)return;
  editingId=Number(r.id);
  editingOriginal = {
    income:r.income, outcome:r.outcome, reason:r.reason, tags:tagsOf(r),
    cash_register_id:r.cash_register_id, unit_price:r.unit_price, unit:r.unit,
    category_id:r.category_id, category_name:r.category_name, category_type:r.category_type, source:r.source
  };
  fillEditor(editingOriginal);
  $("editor-title").textContent=`Edit record #${r.id}`;
  $("add-prepared").textContent="Save changes";$("cancel-edit").classList.remove("hidden");
  navigate("add");
};
$("delete-selected").onclick = () => {
  pendingDeleteIds=[...selected];$("delete-message").textContent=`Delete ${pendingDeleteIds.length} selected record(s)? This cannot be undone.`;openModal("confirm-modal");
};
$("confirm-delete").onclick = async () => {
  const btn=$("confirm-delete");setBusy(btn,true,"Deleting…");
  try {
    for(const id of pendingDeleteIds) await api(`/expenses/${id}`,{method:"DELETE"});
    closeModal("confirm-modal");selected.clear();
    await Promise.all([loadRecords(),loadBalances(),loadTags(),loadCategoryCounts()]);
  } catch(err){alert(err.message);}
  finally{setBusy(btn,false);}
};

async function loadCategoryCounts() {
  try {
    const rows = await api("/summary/by-category");

    categorySummaries = new Map(
      rows.map(r => [Number(r.category_id), r])
    );

    categoryCounts = new Map(
      rows.map(r => [Number(r.category_id), Number(r.record_count)])
    );
  } catch {
    categoryCounts = new Map();
    categorySummaries = new Map();
  }
}
function categoryMatches(c) {
  const type=$("category-type-filter").value;
  if(type&&c.type!==type)return false;
  if(!categorySearchTerms.length)return true;
  const name=c.name.toLowerCase();
  return categorySearchTerms.every(t=>name.includes(t.toLowerCase()));
}
function branchHasMatch(id) {
  return categoryChildren(id).some(c=>categoryMatches(c)||branchHasMatch(c.id));
}
function renderCategoryBranch(parentId = null, depth = 0) {
  return categoryChildren(parentId).map(c => {
    const children = categoryChildren(c.id);
    const has = children.length > 0;
    const match = categoryMatches(c) || branchHasMatch(c.id);

    if (!match) return "";

    const expanded = expandedCategories.has(Number(c.id));
    const count = categoryCounts.get(Number(c.id)) || 0;

    return `
      <div class="category-tree-row category-tree-grid ${c.type === "income" ? "category-income" : "category-outcome"}" data-category-row="${c.id}">
        <div class="category-tree-name" style="--tree-depth:${depth}">
          ${has
            ? `<button type="button" class="tree-toggle" data-toggle-category="${c.id}">${expanded ? "−" : "＋"}</button>`
            : '<span class="tree-spacer"></span>'}
          <strong>${esc(c.name)}</strong>
        </div>

        <span class="category-record-count">
          ${c.type === "income" ? "↗" : "↘"} · #${count}
        </span>

        <button type="button"
                class="category-info-btn"
                data-category-info="${c.id}"
                title="Category information"
                aria-label="Category information">
          ⓘ
        </button>
      </div>
      ${has && expanded ? renderCategoryBranch(c.id, depth + 1) : ""}
    `;
  }).join("");
}
function renderCategorySearchChips() {
  $("category-search-chips").innerHTML=categorySearchTerms.map((t,i)=>`<span class="search-chip">${esc(t)}<button type="button" data-remove-search="${i}">×</button></span>`).join("");
}
function renderCategories() {
  renderCategorySearchChips();
  if(categorySearchTerms.length)categories.forEach(c=>{if(branchHasMatch(c.id))expandedCategories.add(Number(c.id));});
  $("category-list").innerHTML=renderCategoryBranch()||'<div class="category-empty">No categories match these filters.</div>';
}

async function openCategoryInfo(categoryId) {
  const content = $("category-info-content");

  $("category-info-title").textContent = "Category information";
  content.innerHTML = "<p>Loading category information...</p>";

  openModal("category-info-modal");

  try {
    const data = await api(`/categories/${categoryId}/summary`);

    $("category-info-title").textContent = data.category_name;

    content.innerHTML = `
      <div class="category-info-details">
        ${data.description ? `
          <div class="category-info-text">
            <strong>Description</strong>
            <p>${esc(data.description)}</p>
          </div>
        ` : ""}

        ${data.examples ? `
          <div class="category-info-text">
            <strong>Examples</strong>
            <p>${esc(data.examples)}</p>
          </div>
        ` : ""}
        <p><strong>Type:</strong>
          ${data.category_type === "income" ? "Income" : "Outcome"}
        </p>

        <p><strong>Parent category:</strong>
          ${esc(data.parent_category_name || "None")}
        </p>

        <p><strong>Direct records:</strong>
          ${data.direct_record_count}
        </p>

        <p><strong>Total records (including subcategories):</strong>
          ${data.total_record_count}
        </p>

        <div class="category-info-amounts">
          <div class="category-info-amount income">
            <span>Total income</span>
            <strong>${money(data.total_income)}</strong>
          </div>

          <div class="category-info-amount outcome">
            <span>Total outcome</span>
            <strong>${money(data.total_outcome)}</strong>
          </div>
        </div>

        <div class="category-info-amounts">
          <div class="category-info-amount income">
            <span>Direct income</span>
            <strong>${money(data.direct_income)}</strong>
          </div>

          <div class="category-info-amount outcome">
            <span>Direct outcome</span>
            <strong>${money(data.direct_outcome)}</strong>
          </div>
        </div>

        <p><strong>Created:</strong>
          ${data.created_at ? new Date(data.created_at).toLocaleDateString() : "—"}
        </p>

        <h3>Subcategories</h3>
        ${
          data.subcategories.length
            ? data.subcategories.map(c => `
                <p>${esc(c.category_name)} — 🙂 #${c.record_count}</p>
              `).join("")
            : "<p>No subcategories</p>"
        }

        <h3>Members</h3>
        ${
          data.members.length
            ? data.members.map(m => `
                <p>
                  <strong>${esc(m.fullname)}</strong><br>
                  Income: ${money(m.income)}<br>
                  Outcome: ${money(m.outcome)}
                </p>
              `).join("")
            : "<p>No records</p>"
        }

      </div>
    `;
  } catch (err) {
    content.innerHTML = `
      <p>Could not load category information.</p>
      <p>${esc(err.message)}</p>
    `;
  }
}

$("category-list").addEventListener("click", e => {
  const infoBtn = e.target.closest("[data-category-info]");

  if (infoBtn) {
    const id = Number(infoBtn.dataset.categoryInfo);
    openCategoryInfo(id);
    return;
  }

  const toggleBtn = e.target.closest("[data-toggle-category]");
  if (!toggleBtn) return;

  const id = Number(toggleBtn.dataset.toggleCategory);
  expandedCategories.has(id)
    ? expandedCategories.delete(id)
    : expandedCategories.add(id);

  renderCategories();
});
$("category-type-filter").addEventListener("change",renderCategories);
function addCategorySearchTerm() {
  const v=$("category-search-input").value.trim();if(!v)return;
  v.split(/[,;]+/).map(x=>x.trim()).filter(Boolean).forEach(t=>{if(!categorySearchTerms.some(x=>x.toLowerCase()===t.toLowerCase()))categorySearchTerms.push(t);});
  $("category-search-input").value="";renderCategories();
}
$("add-category-search").onclick=addCategorySearchTerm;
$("category-search-input").addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();addCategorySearchTerm();}});
$("category-search-chips").addEventListener("click",e=>{const b=e.target.closest("[data-remove-search]");if(!b)return;categorySearchTerms.splice(Number(b.dataset.removeSearch),1);renderCategories();});
$("clear-category-filters").onclick=()=>{$("category-type-filter").value="";$("category-search-input").value="";categorySearchTerms=[];renderCategories();};

async function loadBalances() {
  try {
    balances=await api("/cash-registers/balances");
    $("cash-register-balances").innerHTML=balances.map(r=>{
      const total=Number(r.income)+Number(r.outcome),incomePct=total?Number(r.income)/total*100:0;
      return `<article class="surface register-balance-card">
        <div class="register-balance-title"><span class="register-icon">▣</span><div><strong>${esc(r.name)}</strong><small>${esc(r.owner_name||"Shared")} · ${Number(r.record_count)} records this month</small></div></div>
        <div class="register-balance-main"><span>Current balance · all time</span><strong class="${Number(r.balance)>=0?"positive":"negative"}">${money(r.balance)} ${esc(r.currency_code)}</strong></div>
        <div class="register-balance-details"><div><span>This month · Income</span><strong class="positive">${money(r.income)}</strong></div><div><span>This month · Expenses</span><strong class="negative">${money(r.outcome)}</strong></div></div>
        <div class="balance-flow-track"><i class="balance-income-part" style="width:${incomePct}%"></i><i class="balance-expense-part" style="width:${100-incomePct}%"></i></div>
      </article>`;
    }).join("") || '<div class="empty-state">No active cash registers.</div>';
  } catch(err){$("cash-register-balances").textContent=err.message;}
}
async function loadTags() {
  try {
    tags=await api("/tags");
    $("tag-list").innerHTML=tags.map(t=>`<div class="data-row tag-grid"><strong>#${esc(t.name)}</strong><span>${Number(t.record_count)}</span><span class="subtle">${t.last_used_date?`Last used ${dateLabel(t.last_used_date)}`:"Not used"}</span><span></span></div>`).join("") || '<div class="category-empty">No tags yet. Add tags while creating records.</div>';
    $("f-tag").setAttribute("list","tag-suggestions");
    let dl=$("tag-suggestions");if(!dl){dl=document.createElement("datalist");dl.id="tag-suggestions";$("f-tag").after(dl);}
    dl.innerHTML=tags.map(t=>`<option value="${esc(t.name)}">`).join("");
  } catch(err){$("tag-list").textContent=err.message;}
}

const statsPersonColors = [
  "#4F86C6", // Blue
  "#D18B47", // Orange
  "#8B70B5", // Purple
  "#399B83"  // Teal
];

function getStatsPersonColor(userId) {
  const index = members.findIndex(m => Number(m.id) === Number(userId));
  return statsPersonColors[index % statsPersonColors.length] || "#4F86C6";
}

function renderStatsPeople() {
  $("stats-users").innerHTML = members.map(m => {
    const color = getStatsPersonColor(m.id);

    return `
      <label class="stats-user-choice" style="--person-color: ${color}">
        <input
          type="checkbox"
          data-stats-person="${m.id}"
          value="${m.id}"
          ${selectedStatsPeople.has(Number(m.id)) ? "checked" : ""}
        >
        <span>${esc(m.fullname)}</span>
      </label>
    `;
  }).join("");
}

$("stats-users").addEventListener("change", e => {
  const input = e.target.closest("[data-stats-person]");
  if (!input) return;
  const id = Number(input.value);
  input.checked ? selectedStatsPeople.add(id) : selectedStatsPeople.delete(id);
  loadStats();
});

function renderCategoryStats(targetId, rows, kind) {
  const amountKey = kind === "income" ? "income" : "outcome";

  const filtered = rows
    .filter(r => r.category_type === kind && Number(r[amountKey]) > 0)
    .sort((a, b) => Number(b[amountKey]) - Number(a[amountKey]));

  const max = Math.max(1, ...filtered.map(r => Number(r[amountKey])));

  $(targetId).innerHTML = filtered.map(r => {
    const value = Number(r[amountKey]);
    const pct = Math.max(0, Math.min(100, value / max * 100));

    const personRows = (r.members || [])
      .map(m => ({
        name: m.fullname || "Unknown",
        amount: Number(m[amountKey]) || 0,
        color: getStatsPersonColor(m.user_id)
      }))
      .filter(m => m.amount > 0);

    const memberTotal = personRows.reduce((sum, m) => sum + m.amount, 0);

    const segments = personRows.map(m => {
      const width = memberTotal > 0 ? (m.amount / memberTotal * 100) : 0;

      return `<i
        class="category-person-segment"
        style="width:${width}%; background:${m.color}"
        title="${esc(m.name)}: ${money(m.amount)}"
      ></i>`;
    }).join("");

    const people = personRows.map(m => `
      <div class="category-member-row">
        <span class="category-member-name">
          <i class="category-member-dot" style="background:${m.color}"></i>
          ${esc(m.name)}
        </span>
        <b>${money(m.amount)}</b>
      </div>
    `).join("");

    return `<div class="category-stat-row">
      <div class="category-stat-heading">
        <strong>${esc(r.category_name)}</strong>
        <b class="${kind === "income" ? "positive" : "negative"}">${money(value)}</b>
      </div>
      <div class="category-stat-track">
        <i class="${kind === "income" ? "income" : "outcome"}" style="width:${pct}%"></i>
      </div>
      <div class="category-person-track">
        ${segments}
      </div>
      <div class="category-members-list">
        ${people}
      </div>
    </div>`;
  }).join("") || `<div class="category-empty">No ${kind} categories for this period.</div>`;
}

async function loadStats() {
  const period = selectedPeriod();
  const ids = [...selectedStatsPeople];
  const params = { ...period };
  if (ids.length) params.user_ids = ids;
  try {
    const [summaryRows, categoryRows] = await Promise.all([
      api(`/summary/by-member?${queryString(params)}`),
      api(`/summary/by-category?${queryString({ ...params, kind: "all" })}`)
    ]);

    const rowsById = new Map(summaryRows.map(r => [Number(r.user_id), r]));
    const visibleMembers = (ids.length ? members.filter(m => ids.includes(Number(m.id))) : members);
    const displayRows = visibleMembers.map(m => {
      const row = rowsById.get(Number(m.id));
      const income = Number(row?.income || 0);
      const outcome = Number(row?.outcome || 0);
      return { user_id: m.id, fullname: m.fullname, income, outcome, net: income - outcome };
    });

    const income = displayRows.reduce((sum, r) => sum + r.income, 0);
    const outcome = displayRows.reduce((sum, r) => sum + r.outcome, 0);
    $("stats-income").textContent = money(income);
    $("stats-expense").textContent = money(outcome);
    $("stats-balance").textContent = money(income - outcome);
    $("stats-selection-note").textContent = ids.length ? `${ids.length} member(s) selected` : "Whole household selected";
    $("stats-breakdown-title").textContent = ids.length ? "Selected members" : "Household overview";

    const max = Math.max(1, ...displayRows.flatMap(r => [r.income, r.outcome]));
    $("stats-comparison").innerHTML = displayRows.map(r => {
      const incomePct = r.income / max * 100;
      const outcomePct = r.outcome / max * 100;
      return `<div class="comparison-row">
        <div class="comparison-name"><strong>${esc(r.fullname)}</strong><span>Net ${money(r.net)}</span></div>
        <div class="comparison-bars"><div class="comparison-bar income" style="width:${incomePct}%"></div><div class="comparison-bar expense" style="width:${outcomePct}%"></div></div>
        <div class="comparison-values"><span class="positive">Income ${money(r.income)}</span><span class="negative">Outcome ${money(r.outcome)}</span></div>
      </div>`;
    }).join("") || '<div class="category-empty">No household members found.</div>';

    renderCategoryStats("income-category-bars", categoryRows, "income");
    renderCategoryStats("outcome-category-bars", categoryRows, "outcome");
  } catch (err) {
    $("stats-comparison").textContent = err.message;
    $("income-category-bars").textContent = err.message;
    $("outcome-category-bars").textContent = err.message;
  }
}

$("stats-period").addEventListener("change", loadStats);
document.querySelectorAll("[data-stats-tab]").forEach(button => {
  button.addEventListener("click", () => {
    const tab = button.dataset.statsTab;
    document.querySelectorAll("[data-stats-tab]").forEach(b => b.classList.toggle("active", b === button));
    ["overview", "income", "outcome"].forEach(name => $("stats-panel-" + name).classList.toggle("hidden", name !== tab));
  });
});

$("simple-name").addEventListener("keydown",e=>{if(e.key==="Enter"){$("simple-save").click();}});
$("receipt-file").addEventListener("change",async e=>{
  const file=e.target.files?.[0];if(!file)return;
  const form=new FormData();form.append("file",file);
  $("receipt-message").textContent="Reading receipt…";
  try {
    const result=await api("/receipts/extract",{method:"POST",body:form});
    if(result.reason)$("reason").value=result.reason;
    if(result.outcome!=null){$("expense-amount").value=formatAmount(result.outcome);setKind("outcome");}
    if(result.income!=null){$("income-amount").value=formatAmount(result.income);setKind("income");}
    if(result.unit)$("unit").value=result.unit;
    if(result.unit_price!=null)$("unit-price").value=formatAmount(result.unit_price);
    $("receipt-file").dataset.receiptSource="receipt";
    updateQuantity();
    $("receipt-message").textContent="Receipt extracted. Review the fields and choose a category.";
  } catch(err){$("receipt-message").textContent=err.message;}
});
$("expense-form").addEventListener("reset",()=>{delete $("receipt-file").dataset.receiptSource;});

initialize();
