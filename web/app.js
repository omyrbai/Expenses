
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

const headers = () => ({
    "X-Telegram-Init-Data": initData
});

async function api(path, opts = {}) {
    const r = await fetch(path, {
        ...opts,
        headers: {
            ...headers(),
            ...(opts.headers || {})
        }
    });

    const d = await r.json().catch(() => ({}));

    if (!r.ok) {
        throw Error(d.detail || `HTTP ${r.status}`);
    }

    return d;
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
    document.querySelectorAll(".panel").forEach(x =>
        x.classList.toggle("hidden", x.id !== id)
    );

    document.querySelectorAll(".tab").forEach(x =>
        x.classList.toggle("active", x.dataset.tab === id)
    );
}

document.querySelectorAll(".tab").forEach(b => {
    b.onclick = () => tab(b.dataset.tab);
});

function updateCats() {
    const type = $("kind").value;

    $("category").innerHTML =
        '<option value="">No category</option>' +
        cats
            .filter(c => c.type === type)
            .map(c => `<option value="${c.id}">${esc(c.name)}</option>`)
            .join("");
}

async function refresh() {
    const [me, s, regs, c] = await Promise.all([
        api("/api/me"),
        api("/api/summary"),
        api("/api/cash-registers"),
        api("/api/categories")
    ]);

    $("user-label").textContent = me.first_name;
    $("income-total").textContent = money(s.income);
    $("outcome-total").textContent = money(s.outcome);
    $("net-total").textContent = money(s.net);

    cats = c;

    $("cash-register").innerHTML = regs
        .map(x =>
            `<option value="${x.id}">${esc(x.name)} (${x.currency_code})</option>`
        )
        .join("");

    updateCats();

    const rows = await api("/api/expenses");

    $("records-list").innerHTML = rows.length
        ? rows.map(x => {
            const inc = x.income !== null;

            return `
                <div class="record">
                    <div>
                        <b>${esc(x.reason)}</b>
                        <div class="meta">
                            ${x.expense_date}
                            ${x.tag ? " · #" + esc(x.tag) : ""}
                        </div>
                    </div>
                    <b class="${inc ? "positive" : "negative"}">
                        ${inc ? "+" : "−"}${money(inc ? x.income : x.outcome)}
                    </b>
                </div>
            `;
        }).join("")
        : "No records yet.";
}

// Expense / Income amount fields

const expenseInput = $("expense-amount");
const incomeInput = $("income-amount");

function resetAmountFields() {
    expenseInput.value = "";
    incomeInput.value = "";

    expenseInput.classList.remove("filled", "collapsed");
    incomeInput.classList.remove("filled", "collapsed");

    $("kind").value = "";
    updateCats();
}

function activateAmount(kind) {
    const active = kind === "outcome" ? expenseInput : incomeInput;
    const other = kind === "outcome" ? incomeInput : expenseInput;

    // Only one transaction type can have an amount.
    other.value = "";
    other.classList.remove("filled");
    other.classList.add("collapsed");

    active.classList.remove("collapsed");

    $("kind").value = kind;
    updateCats();
}

function updateAmountAppearance(input, kind) {
    if (input.value.trim() !== "") {
        activateAmount(kind);
        input.classList.add("filled");
    } else {
        input.classList.remove("filled");
    }
}

expenseInput.addEventListener("focus", () => {
    activateAmount("outcome");
});

incomeInput.addEventListener("focus", () => {
    activateAmount("income");
});

expenseInput.addEventListener("input", () => {
    updateAmountAppearance(expenseInput, "outcome");
});

incomeInput.addEventListener("input", () => {
    updateAmountAppearance(incomeInput, "income");
});

expenseInput.addEventListener("blur", () => {
    if (expenseInput.value.trim() === "") {
        resetAmountFields();
    }
});

incomeInput.addEventListener("blur", () => {
    if (incomeInput.value.trim() === "") {
        resetAmountFields();
    }
});

// Refresh records

$("refresh").onclick = () =>
    refresh().catch(e => $("error").textContent = e.message);

// Set today's date using local time

function todayLocal() {
    const d = new Date();
    const offset = d.getTimezoneOffset() * 60000;
    return new Date(d.getTime() - offset).toISOString().slice(0, 10);
}

$("date").value = todayLocal();

// Save expense or income

$("expense-form").onsubmit = async e => {
    e.preventDefault();

    $("form-message").textContent = "";

    const k = $("kind").value;

    const activeInput = k === "outcome"
        ? expenseInput
        : k === "income"
            ? incomeInput
            : null;

    if (!activeInput || !activeInput.value.trim()) {
        $("form-message").textContent =
            "Enter an expense or income amount.";
        return;
    }

    const amount = Number(activeInput.value);

    if (!Number.isFinite(amount) || amount <= 0) {
        $("form-message").textContent =
            "Please enter a valid amount greater than zero.";
        return;
    }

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
        [k]: amount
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

        $("expense-form").reset();
        resetAmountFields();

        $("date").value = todayLocal();

        tab("records");

    } catch (err) {
        $("form-message").textContent = err.message;
    }
};

// Receipt AI

$("extract").onclick = async () => {
    const f = $("receipt-file").files[0];

    if (!f) {
        $("receipt-result").textContent = "Choose an image first.";
        return;
    }

    const fd = new FormData();
    fd.append("file", f);

    $("receipt-result").textContent = "Extracting…";

    try {
        $("receipt-result").textContent = JSON.stringify(
            await api("/api/receipts/extract", {
                method: "POST",
                body: fd
            }),
            null,
            2
        );
    } catch (e) {
        $("receipt-result").textContent = e.message;
    }
};

// Initial loading

(async () => {
    if (!initData) {
        $("error").textContent =
            "Open this app from your Telegram bot. Telegram authentication is required.";
        return;
    }

    try {
        await refresh();
    } catch (e) {
        $("error").textContent = e.message;
    }
})();
