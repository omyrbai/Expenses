const tg = window.Telegram?.WebApp;

tg?.ready();
tg?.expand();

const initData = tg?.initData || "";
const $ = id => document.getElementById(id);

console.log("Telegram WebApp diagnostic:", {
    telegramAvailable: Boolean(window.Telegram),
    webAppAvailable: Boolean(tg),
    platform: tg?.platform || "unavailable",
    version: tg?.version || "unavailable",
    initDataLength: initData.length,
    userAvailable: Boolean(tg?.initDataUnsafe?.user)
});
let cats = [];
const headers = () => ({"X-Telegram-Init-Data": initData});

async function api(path, opts = {}) {
    const r = await fetch(path, {...opts, headers: {...headers(), ...(opts.headers || {})}});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Error(d.detail || `HTTP ${r.status}`);
    return d
}

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
}[c]));
const money = n => new Intl.NumberFormat().format(Number(n || 0));

function tab(id) {
    document.querySelectorAll(".panel").forEach(x => x.classList.toggle("hidden", x.id !== id));
    document.querySelectorAll(".tab").forEach(x => x.classList.toggle("active", x.dataset.tab === id))
}

document.querySelectorAll(".tab").forEach(b => b.onclick = () => tab(b.dataset.tab));

function updateCats() {
    const type = $("kind").value;
    $("category").innerHTML = '<option value="">No category</option>' + cats.filter(c => c.type === type).map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("")
}

async function refresh() {
    const [me, s, regs, c] = await Promise.all([api("/api/me"), api("/api/summary"), api("/api/cash-registers"), api("/api/categories")]);
    $("user-label").textContent = me.first_name;
    $("income-total").textContent = money(s.income);
    $("outcome-total").textContent = money(s.outcome);
    $("net-total").textContent = money(s.net);
    cats = c;
    $("cash-register").innerHTML = regs.map(x => `<option value="${x.id}">${esc(x.name)} (${x.currency_code})</option>`).join("");
    updateCats();
    const rows = await api("/api/expenses");
    $("records-list").innerHTML = rows.length ? rows.map(x => {
        const inc = x.income !== null;
        return `<div class="record"><div><b>${esc(x.reason)}</b><div class="meta">${x.expense_date}${x.tag ? " · #" + esc(x.tag) : ""}</div></div><b class="${inc ? "positive" : "negative"}">${inc ? "+" : "−"}${money(inc ? x.income : x.outcome)}</b></div>`
    }).join("") : "No records yet."
}

document.querySelectorAll(".type-field").forEach(field => {
    field.addEventListener("click", () => {
        const kind = field.dataset.kind;

        $("kind").value = kind;

        document.querySelectorAll(".type-field").forEach(item => {
            const selected = item === field;

            item.classList.toggle("selected", selected);
            item.setAttribute("aria-pressed", selected ? "true" : "false");
        });

        updateCats();
    });
});
$("refresh").onclick = () => refresh().catch(e => $("error").textContent = e.message);
$("date").value = new Date().toISOString().slice(0, 10);
$("expense-form").onsubmit = async e => {
    e.preventDefault();

    const k = $("kind").value;
    const tags = $("tag").value
    .split(",")
    .map(tag => tag.trim())
    .filter(Boolean);

    const p = {
        expense_date: $("date").value,
        reason: $("reason").value.trim(),
        cash_register_id: Number($("cash-register").value),
        category_id: $("category").value
            ? Number($("category").value)
            : null,
        tags: tags,
        source: "manual",
        [k]: Number($("amount").value)
    };

    try {
        await api("/api/expenses", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify(p)
        });

        await refresh();
        tab("records");
        $("expense-form").reset();
        $("date").value = new Date().toISOString().slice(0, 10);

    } catch (err) {
        $("form-message").textContent = err.message;
    }
};
$("extract").onclick = async () => {
    const f = $("receipt-file").files[0];
    if (!f) {
        $("receipt-result").textContent = "Choose an image first.";
        return
    }
    const fd = new FormData();
    fd.append("file", f);
    $("receipt-result").textContent = "Extracting…";
    try {
        $("receipt-result").textContent = JSON.stringify(await api("/api/receipts/extract", {
            method: "POST",
            body: fd
        }), null, 2)
    } catch (e) {
        $("receipt-result").textContent = e.message
    }
};
(async () => {
    if (!initData) {
        $("error").textContent = "Open this app from your Telegram bot. Telegram authentication is required.";
        return
    }
    try {
        await refresh()
    } catch (e) {
        $("error").textContent = e.message
    }
})();
