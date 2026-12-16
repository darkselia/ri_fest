window.initApplicationForm = (document) => {
    "use strict";
    const form = document.querySelector("[data-application-form]");
    const answers = () => JSON.stringify([...form.querySelectorAll('input[name^="field_"], select[name^="field_"], textarea[name^="field_"]')].map(field => {
        if (["checkbox", "radio"].includes(field.type)) return field.checked;
        if (field.multiple) return [...field.selectedOptions].map(option => option.value);
        return field.value;
    }));
    let initialAnswers;
    document.querySelectorAll("[data-auto-select] select").forEach(select => {
        const panel = select.form.querySelector("[data-festival-switch]");
        let previous = select.value;
        let selected = previous;
        const close = () => {
            panel.hidden = true;
            select.focus();
        };
        panel?.querySelector("[data-switch-cancel]").addEventListener("click", close);
        panel?.querySelector("[data-switch-confirm]").addEventListener("click", () => {
            select.value = selected;
            close();
            select.form.requestSubmit();
        });
        panel?.addEventListener("keydown", event => {
            if (event.key === "Escape") {
                event.preventDefault();
                close();
            }
        });
        select.addEventListener("change", () => {
            if (form && answers() !== initialAnswers && panel) {
                selected = select.value;
                select.value = previous;
                panel.hidden = false;
                panel.querySelector("button").focus();
                return;
            }
            previous = select.value;
            select.form.requestSubmit();
        });
    });
    if (!form) return;
    const output = document.querySelector("[data-application-total]");
    const balance = output?.closest("[data-balance]");
    const initiallyDisabled = new WeakSet(
        [...form.querySelectorAll('[data-service-group] input[type="checkbox"][data-kopecks]')]
        .filter(box => box.disabled)
    );
    const costGroups = new Map([...(balance?.querySelectorAll("[data-cost-group]") ?? [])]
        .map(group => [group.dataset.costGroup, group]));
    const costFees = new Map([...(balance?.querySelectorAll("[data-cost-fee]") ?? [])]
        .map(fee => [fee.dataset.costFee, fee]));
    const money = value => `${(value / 100n).toLocaleString("ru-RU")},${(value % 100n).toString().padStart(2, "0")} ₽`;
    const update = () => {
        if (!output) return;
        let total = BigInt(output.dataset.fixedKopecks || "0");
        form.querySelectorAll("[data-date-fee-kopecks]").forEach(block => {
            const amount = BigInt(block.dataset.dateFeeKopecks);
            total += amount;
            const fee = costFees.get(block.dataset.feeField);
            if (fee) fee.textContent = money(amount);
        });
        form.querySelectorAll("[data-service-group]").forEach(group => {
            let subtotal = 0n;
            const selected = new Set();
            group.querySelectorAll("input[data-kopecks]:checked").forEach(box => {
                subtotal += BigInt(box.dataset.kopecks);
                selected.add(box.value);
            });
            const costGroup = costGroups.get(group.dataset.serviceGroup);
            if (costGroup) {
                const rows = [...costGroup.querySelectorAll("[data-cost-option]")];
                rows.forEach(row => {
                    row.hidden = !selected.has(row.dataset.costOption);
                });
                costGroup.hidden = rows.every(row => row.hidden);
            }
            const target = group.querySelector("[data-group-total]");
            if (target) target.textContent = money(subtotal);
            total += subtotal;
        });
        const unavailable = !!form.querySelector("[data-fee-error]");
        output.textContent = unavailable ? "Недоступно" : money(total);
        const result = balance?.querySelector("[data-balance-result]");
        if (result) {
            result.hidden = unavailable;
            if (unavailable) return;
            const paid = BigInt(balance.dataset.paidKopecks || "0");
            result.dataset.balanceState = total > paid ? "due" : paid > total ? "overpaid" : "settled";
            balance.querySelector("[data-balance-paid]").textContent = money(paid);
            result.querySelector("span").textContent = total > paid ? balance.dataset.balanceDueLabel : paid > total ? balance.dataset.balanceOverpaidLabel : balance.dataset.balanceSettledLabel;
            result.querySelector("strong").textContent = total > paid ? money(total - paid) : paid > total ? money(paid - total) : "";
        }
    };
    const refusal = group => {
        const boxes = [...group.querySelectorAll('input[type="checkbox"][data-kopecks]')];
        const optedOut = boxes.some(box => box.dataset.optOut && box.checked);
        boxes.forEach(box => {
            if (!box.dataset.optOut) {
                if (optedOut) box.checked = false;
                box.disabled = initiallyDisabled.has(box) || optedOut;
            }
        });
    };
    form.querySelectorAll("[data-service-group]").forEach(refusal);
    initialAnswers = answers();
    form.addEventListener("change", event => {
        const group = event.target.closest("[data-service-group]");
        if (group) refusal(group);
        update();
    });
    form.addEventListener("fees-updated", update);
    update();
};
window.initApplicationForm(document);
