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
let preparedRecords = [];
let editingIndex = null;

// AI category suggestion state
let categoryWasManuallySelected = false;
let categoryCheckKey = "";
let pendingNewCategory = null;
let categoryRequestId = 0;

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


function parseAmount(value) {
    let s = String(value).trim().replace(/[\s\u00A0\u202F]/g, "");

    if (!s) return NaN;

    // Comma means shorthand in thousands, e.g. 24,5 = 24500.
    if (s.includes(",")) {
        return Number(s.replace(",", ".")) * 1000;
    }

    // Dot means a normal decimal amount.
    const amount = Number(s);

    // Whole numbers below 1000 are shorthand in thousands.
    // Example: 14 = 14000.
    if (Number.isInteger(amount) && amount > 0 && amount < 1000) {
        return amount * 1000;
    }

    return amount;
}

function formatAmount(value) {
    return new Intl.NumberFormat("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
    }).format(value).replace(/,/g, " ");
}

function formatAmountOnBlur(input) {
    if (!input.value.trim()) return;

    const amount = parseAmount(input.value);

    if (Number.isFinite(amount) && amount >= 0) {
        input.value = formatAmount(amount);
    }
}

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

function updateCats(selectedId = null) {
    const type = $("kind").value;

    $("category").innerHTML =
        '<option value="">No category</option>' +
        cats
            .filter(c => c.type === type)
            .map(c =>
                `<option value="${c.id}">${esc(c.name)}</option>`
            )
            .join("");

    if (selectedId !== null) {
        $("category").value = String(selectedId);
    }
}

async function checkCategory() {
    const reason = $("reason").value.trim();
    const type = $("kind").value;
    const message = $("category-ai-message");

    if (!reason || !type || categoryWasManuallySelected) {
        message.textContent = "";
        pendingNewCategory = null;
        return;
    }

    const checkKey = `${type}:${reason}`;

    // Do not repeat the same request.
    if (categoryCheckKey === checkKey) {
        return;
    }

    categoryCheckKey = checkKey;
    pendingNewCategory = null;

    const requestId = ++categoryRequestId;

    message.textContent = "Checking category...";

    try {
        const result = await api("/api/categories/suggest", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                reason,
                type
            })
        });

        // Ignore outdated responses.
        if (
            requestId !== categoryRequestId ||
            $("reason").value.trim() !== reason ||
            $("kind").value !== type
        ) {
            return;
        }

        if (categoryWasManuallySelected) {
            message.textContent = "";
            return;
        }

        if (result.status === "existing" && result.category_id) {
            $("category").value = String(result.category_id);

            message.textContent =
                `Existing category selected: ${result.category_name}`;

        } else if (result.status === "new" && result.category_name) {
            pendingNewCategory = {
                name: result.category_name,
                type
            };

            $("category").value = "";

            message.textContent =
                `AI suggests a new category: ${result.category_name}. It will be created when you save the record.`;

        } else {
            $("category").value = "";

            message.textContent =
                "AI could not determine a suitable category. Please select one.";
        }

    } catch (error) {
        if (requestId === categoryRequestId) {
            message.textContent =
                "Could not check category. You can select one manually.";
        }

        console.error("AI category suggestion error:", error);
    }
}

// AI category suggestion events

$("reason").addEventListener("input", () => {
    categoryCheckKey = "";
    pendingNewCategory = null;
    categoryRequestId++;

    if (!categoryWasManuallySelected) {
        $("category").value = "";
    }

    $("category-ai-message").textContent = "";
});
// Suggest unit of measurement based on description

const unitRules = [
    { unit: "kg", words: /\b(fish|meat|beef|chicken|rice|sugar|flour|potato|onion|apple|banana|tomato|sazan|go'sht|guruch|shakar|un|kartoshka|piyoz|olma|baliq)\b/i },
    { unit: "litre", words: /\b(milk|water|oil|juice|petrol|diesel|benzin|sut|suv|yog')\b/i },
    { unit: "piece", words: /\b(egg|eggs|bread|loaf|phone|chair|table|non|tuxum|dona)\b/i },
    { unit: "pack", words: /\b(pack|packet|sachet|paket|qadoq)\b/i },
    { unit: "box", words: /\b(box|carton|quti|korobka)\b/i },
    { unit: "metre", words: /\b(cable|wire|rope|fabric|cloth|kabel|sim|mato)\b/i },
    { unit: "m2", words: /\b(tile|carpet|flooring|laminate|plitka|kovrolin)\b/i },
    { unit: "m3", words: /\b(concrete|sand|gravel|beton|qum|shag'al)\b/i },
    { unit: "hour", words: /\b(repair|service|labour|work|ta'mirlash|xizmat)\b/i },
    { unit: "day", words: /\b(rent|rental|daily|ijara)\b/i }
];

function suggestUnit() {
    const description = $("reason").value.trim().toLowerCase();
    const select = $("unit");

    if (!description) return;

    const matchedRule = unitRules.find(rule =>
        rule.words.test(description)
    );

    if (!matchedRule) return;

    const selectedValue = select.value;
    const options = Array.from(select.options);

    // Keep the placeholder first and move the suggested unit to the top.
    const placeholder = options.find(option => option.value === "");
    const suggested = options.find(
        option => option.value === matchedRule.unit
    );

    if (!suggested) return;

    const remaining = options.filter(
        option => option.value !== "" &&
                  option.value !== matchedRule.unit
    );

    select.innerHTML = "";

    if (placeholder) select.appendChild(placeholder);

    select.appendChild(suggested);

    remaining.forEach(option => select.appendChild(option));

    // Preserve the user's previous selection.
    select.value = selectedValue || matchedRule.unit;
}

$("reason").addEventListener("input", suggestUnit);

$("reason").addEventListener("blur", () => {
    checkCategory();
});

$("category").addEventListener("change", () => {
    categoryWasManuallySelected = $("category").value !== "";

    pendingNewCategory = null;
    $("category-ai-message").textContent = "";
});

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

    const currentRegister = $("cash-register").value;

    $("cash-register").innerHTML = regs
        .map(x =>
            `<option value="${x.id}">${esc(x.name)} (${esc(x.currency_code)})</option>`
        )
        .join("");

    if (regs.some(x => String(x.id) === currentRegister)) {
        $("cash-register").value = currentRegister;
    }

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
                            ${esc(x.expense_date)}
                            ${x.tag ? " · #" + esc(x.tag) : ""}
                        </div>

                        ${x.unit_price ? `
                            <div class="meta">
                                Unit price: ${money(x.unit_price)}
                                ${x.quantity !== null && x.quantity !== undefined
                                    ? ` · Quantity: ${Number(x.quantity).toFixed(4)} ${esc(x.unit || "")}`
                                    : ""}
                            </div>
                        ` : ""}
                    </div>
                    <b class="${inc ? "positive" : "negative"}">
                        ${inc ? "+" : "−"}${money(inc ? x.income : x.outcome)}
                    </b>
                </div>
            `;
        }).join("")
        : "No records yet.";
}

// Unit price and calculated quantity

const unitPriceInput = $("unit-price");

function updateCalculatedQuantity() {
    const amountInput = $("kind").value === "income"
        ? incomeInput
        : expenseInput;

    const amount = parseAmount(amountInput.value);
    const unitPrice = parseAmount(unitPriceInput.value);
    const unit = $("unit").value;

    const quantityElement = $("calculated-quantity");

    if (
        !Number.isFinite(amount) ||
        amount <= 0 ||
        !Number.isFinite(unitPrice) ||
        unitPrice <= 0
    ) {
        quantityElement.textContent = "—";
        return;
    }

    const quantity = amount / unitPrice;

    quantityElement.textContent =
        `${quantity.toFixed(4)} ${unit}`;
}

unitPriceInput.addEventListener("blur", () => {
    formatAmountOnBlur(unitPriceInput);
    updateCalculatedQuantity();
});

unitPriceInput.addEventListener("input", updateCalculatedQuantity);

$("unit").addEventListener("change", updateCalculatedQuantity);

// Amount fields

const expenseInput = $("expense-amount");
const incomeInput = $("income-amount");

function resetAmountFields() {
    expenseInput.value = "";
    incomeInput.value = "";

    expenseInput.classList.remove("filled", "collapsed");
    incomeInput.classList.remove("filled", "collapsed");

    $("type-selector").classList.remove(
        "active-expense",
        "active-income"
    );

    $("kind").value = "";
    updateCats();

    $("form-message").textContent =
        "Expense: " + expenseInput.className +
        " | Income: " + incomeInput.className +
        " | Parent: " + $("type-selector").className;
}

function activateAmount(kind) {
    const previousKind = $("kind").value;
    const active = kind === "outcome" ? expenseInput : incomeInput;
    const other = kind === "outcome" ? incomeInput : expenseInput;

    $("type-selector").classList.toggle(
        "active-expense",
        kind === "outcome"
    );
    $("type-selector").classList.toggle(
        "active-income",
        kind === "income"
    );

    // Hide the inactive field, but preserve its value.
    other.classList.add("collapsed");

    // Show and expand the active field.
    active.classList.remove("collapsed");

    $("kind").value = kind;
    updateCats();

    if (previousKind && previousKind !== kind) {
        categoryWasManuallySelected = false;
        categoryCheckKey = "";
        pendingNewCategory = null;
        categoryRequestId++;

        $("category-ai-message").textContent = "";
    }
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
    updateCalculatedQuantity();
});

incomeInput.addEventListener("input", () => {
    updateAmountAppearance(incomeInput, "income");
    updateCalculatedQuantity();
});

expenseInput.addEventListener("blur", () => {
    if (expenseInput.value.trim() === "") {
        resetAmountFields();
        updateCalculatedQuantity();
        return;
    }

    formatAmountOnBlur(expenseInput);
    updateCalculatedQuantity();
});

incomeInput.addEventListener("blur", () => {
    if (incomeInput.value.trim() === "") {
        resetAmountFields();
        updateCalculatedQuantity();
        return;
    }

    formatAmountOnBlur(incomeInput);
    updateCalculatedQuantity();
});
// Date

function todayLocal() {
    const d = new Date();
    const offset = d.getTimezoneOffset() * 60000;
    return new Date(d.getTime() - offset).toISOString().slice(0, 10);
}

$("date").value = todayLocal();

// Reset editor

function resetEditor() {
    $("expense-form").reset();

    resetAmountFields();
    categoryWasManuallySelected = false;
    categoryCheckKey = "";
    pendingNewCategory = null;
    categoryRequestId++;

    $("category-ai-message").textContent = "";

    $("date").value = todayLocal();

    $("editor-title").textContent = "New record";
    $("add-prepared").textContent = "+ Add another record";

    $("cancel-edit").classList.add("hidden");

    $("form-message").textContent = "";
    // Reset calculated quantity display
    $("calculated-quantity").textContent = "—";
    editingIndex = null;
}

// Render prepared records

function renderPrepared() {
    const section = $("prepared-section");

    section.classList.toggle("hidden", preparedRecords.length === 0);

    $("cash-register").disabled = preparedRecords.length > 0;

    if (preparedRecords.length === 0) {
        $("prepared-list").innerHTML = "";
        $("prepared-outcome").textContent = "0";
        $("prepared-income").textContent = "0";
        return;
    }

    const totalOutcome = preparedRecords.reduce(
        (sum, x) => sum + Number(x.outcome || 0), 0
    );

    const totalIncome = preparedRecords.reduce(
        (sum, x) => sum + Number(x.income || 0), 0
    );

    $("prepared-outcome").textContent = money(totalOutcome);
    $("prepared-income").textContent = money(totalIncome);

    $("prepared-list").innerHTML = preparedRecords.map((x, index) => {
        const isIncome = x.income !== null;
        const amount = isIncome ? x.income : x.outcome;
        const calculatedQuantity = x.unit_price
            ? amount / x.unit_price
            : null;
        const category = cats.find(
            c => c.id === x.category_id
        );

        return `
            <div class="record prepared-record">
                <div class="prepared-info">
                    <b>${esc(x.reason)}</b>

                    <div class="meta">
                        ${isIncome ? "Income" : "Expense"}
                        · ${esc(category?.name || "No category")}
                    </div>

                    <div class="meta">
                        ${x.tags.length
                            ? x.tags.map(t => "#" + esc(t)).join(" ")
                            : "No tags"}
                    </div>
                    ${x.unit_price ? `
                        <div class="meta">
                            Unit price: ${money(x.unit_price)}
                            ${calculatedQuantity !== null
                                ? ` · Quantity: ${calculatedQuantity.toFixed(4)} ${esc(x.unit || "")}`
                                : ""}
                        </div>
                    ` : ""}
                </div>

                <b class="${isIncome ? "positive" : "negative"}">
                    ${isIncome ? "+" : "−"}${money(amount)}
                </b>

                <div class="prepared-actions">
                    <button
                        type="button"
                        data-action="edit"
                        data-index="${index}"
                        aria-label="Edit record"
                        title="Edit">
                        ✎
                    </button>

                    <button
                        type="button"
                        data-action="delete"
                        data-index="${index}"
                        aria-label="Delete record"
                        title="Delete">
                        ×
                    </button>
                </div>
            </div>
        `;
    }).join("");
}

// Add, edit and delete prepared records

$("expense-form").onsubmit = e => {
    e.preventDefault();

    $("form-message").textContent = "";

    const kind = $("kind").value;

    const activeInput = kind === "outcome"
        ? expenseInput
        : kind === "income"
            ? incomeInput
            : null;

    if (!activeInput || !activeInput.value.trim()) {
        $("form-message").textContent =
            "Enter an expense or income amount.";
        return;
    }

    const amount = parseAmount(activeInput.value);

    if (!Number.isFinite(amount) || amount <= 0) {
        $("form-message").textContent =
            "Please enter a valid amount greater than zero.";
        return;
    }

    const reason = $("reason").value.trim();

    if (!reason) {
        $("form-message").textContent =
            "Enter a description.";
        return;
    }

    const cashRegisterId = Number($("cash-register").value);

    if (!cashRegisterId) {
        $("form-message").textContent =
            "Select a cash register.";
        return;
    }

    const tags = $("tag").value
        .split(",")
        .map(tag => tag.trim())
        .filter(Boolean);
    const unitPriceText = $("unit-price").value.trim();

    const unitPrice = unitPriceText
        ? parseAmount(unitPriceText)
        : null;

    if (unitPriceInput && (!Number.isFinite(unitPrice) || unitPrice <= 0)) {
        $("form-message").textContent =
            "Please enter a valid unit price greater than zero.";
        return;
    }

    const unit = $("unit").value || null;
    const record = {
        expense_date: $("date").value,
        reason,
        cash_register_id: cashRegisterId,
        category_id: $("category").value
            ? Number($("category").value)
            : null,
        pending_category_name: pendingNewCategory?.name ?? null,
        pending_category_type: pendingNewCategory?.type ?? null,
        tags,
        unit_price: unitPrice,
        unit: unit,
        source: "manual",
        outcome: kind === "outcome" ? amount : null,
        income: kind === "income" ? amount : null
    };

    if (editingIndex !== null) {
        preparedRecords[editingIndex] = record;
    } else {
        preparedRecords.push(record);
    }

    resetEditor();

    $("batch-message").textContent = "";

    renderPrepared();
};

// Prepared record actions

$("prepared-list").addEventListener("click", e => {
    const button = e.target.closest("button[data-action]");

    if (!button) return;

    const index = Number(button.dataset.index);
    const action = button.dataset.action;

    if (!Number.isInteger(index) || !preparedRecords[index]) {
        return;
    }

    if (action === "delete") {
        preparedRecords.splice(index, 1);

        if (editingIndex === index) {
            resetEditor();
        } else if (editingIndex !== null && editingIndex > index) {
            editingIndex--;
        }

        renderPrepared();
        return;
    }

    if (action === "edit") {
        const record = preparedRecords[index];

        editingIndex = index;

        $("editor-title").textContent = "Edit prepared record";
        $("add-prepared").textContent = "Update prepared record";
        $("cancel-edit").classList.remove("hidden");

        $("reason").value = record.reason;
        $("date").value = record.expense_date;
        $("tag").value = record.tags.join(", ");
        $("unit-price").value = record.unit_price ?? "";
        $("unit").value = record.unit ?? "";

        formatAmountOnBlur(unitPriceInput);
        if (record.outcome !== null) {
            expenseInput.value = formatAmount(record.outcome);
            activateAmount("outcome");
            expenseInput.classList.add("filled");
        } else {
            incomeInput.value = formatAmount(record.income);
            activateAmount("income");
            incomeInput.classList.add("filled");
        }
        updateCalculatedQuantity();

        updateCats(record.category_id);

        categoryWasManuallySelected = Boolean(record.category_id);
        categoryCheckKey = "";
        pendingNewCategory = record.pending_category_name
            ? {
                name: record.pending_category_name,
                type: record.pending_category_type
            }
            : null;

        categoryRequestId++;
        $("category-ai-message").textContent = "";

        if (pendingNewCategory) {
            $("category-ai-message").textContent =
                `AI suggests a new category: ${pendingNewCategory.name}. It will be created when you save the record.`;
        }


        $("form-message").textContent = "";

        $("editor-section").scrollIntoView({
            behavior: "smooth",
            block: "start"
        });
    }
});

// Cancel editing

$("cancel-edit").onclick = () => {
    resetEditor();
};

// Save all prepared records

$("save-all").onclick = async () => {
    if (preparedRecords.length === 0) {
        return;
    }

    if (editingIndex !== null) {
        $("batch-message").textContent =
            "Please finish or cancel editing before saving.";
        return;
    }

    const button = $("save-all");

    button.disabled = true;
    button.textContent = "Saving...";

    $("batch-message").textContent = "";

    try {
        await api("/api/expenses/batch", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify(preparedRecords)
        });

        preparedRecords = [];

        resetEditor();
        renderPrepared();

        $("batch-message").textContent =
            "All records saved successfully.";

        await refresh();

        tab("records");

    } catch (err) {
        $("batch-message").textContent =
            "Could not save records: " + err.message;
    } finally {
        button.disabled = false;
        button.textContent = "Save all records";
    }
};

// Refresh records

$("refresh").onclick = () =>
    refresh().catch(e => $("error").textContent = e.message);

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
        renderPrepared();
    } catch (e) {
        $("error").textContent = e.message;
    }
})();