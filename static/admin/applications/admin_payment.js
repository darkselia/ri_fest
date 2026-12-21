(() => {
    "use strict";
    const payment = document.querySelector("[data-payment-form]");
    if (!payment) return;
    const endpoint = new URL(payment.getAttribute("action") || location.href, location.href);
    const panel = payment.closest("[data-payment-panel]");
    const notice = payment.querySelector("[data-payment-status]");
    const refresh = payment.querySelector("[data-payment-refresh]");
    const retry = payment.querySelector("[data-payment-retry]");
    const amount = payment.elements.amount;
    const answerVersion = document.querySelector("[data-application-form] input[name='version']");
    let canChange = true;
    let pendingRequest = null;
    const show = messages => window.adminFinance.show(notice, messages);
    const send = async (url, options) => {
        const retrying = options.method === "POST" && window.adminFinance.blocked;
        if (!window.adminFinance.begin("payment")) return;
        let uncertain = false;
        try {
            const {
                response,
                data
            } = await window.adminFinance.request(url, options);
            if (!Array.isArray(data.errors) || typeof data.can_change_payment !== "boolean") {
                throw new Error("Invalid payment response");
            }
            if (response.ok && options.method === "GET" &&
                !["pending", "completed"].includes(data.operation_status)) {
                throw new Error("Invalid operation status");
            }
            if (response.ok && options.method === "GET" &&
                ((data.operation_status === "pending" && data.payment_version !== options.headers["X-Payment-Version"]) ||
                    (data.operation_status === "completed" && typeof data.message !== "string"))) {
                throw new Error("Invalid operation result");
            }
            const snapshotResult = document.querySelector("[data-snapshot-result]");
            if (data.amount_display !== undefined && snapshotResult &&
                (!['due', 'overpaid', 'settled'].includes(data.balance_state) ||
                    typeof data.balance_label !== 'string' || typeof data.balance_amount_display !== 'string')) {
                throw new Error("Invalid balance response");
            }
            if (data.amount_display !== undefined) {
                panel.querySelector("[data-payment-amount]").textContent = data.amount_display;
                if ((response.ok && !data.errors.length) || (options.method === "POST" && !retrying)) {
                    payment.elements.payment_version.value = data.payment_version;
                }
                const balance = document.querySelector("[data-balance]");
                if (balance && data.paid_kopecks !== undefined) {
                    balance.dataset.paidKopecks = data.paid_kopecks;
                    document.querySelector("[data-application-form]")?.dispatchEvent(new Event("fees-updated"));
                }
                const snapshotPaid = document.querySelector("[data-snapshot-paid]");
                if (snapshotPaid && snapshotResult) {
                    snapshotPaid.textContent = `${data.amount_display} ₽`;
                    snapshotResult.dataset.balanceState = data.balance_state;
                    snapshotResult.querySelector("span").textContent = data.balance_label;
                    snapshotResult.querySelector("strong").textContent = data.balance_amount_display;
                }
            }
            if (data.answer_version && answerVersion) answerVersion.value = data.answer_version;
            canChange = data.can_change_payment;
            payment.dataset.readonly = String(!canChange);
            show([
                ...data.errors,
                data.message,
                data.warning,
                !canChange && "Изменение оплаты этой анкеты недоступно."
            ]);
            if (options.method === "POST") {
                if (retrying && canChange && (!response.ok || data.errors.length)) {
                    uncertain = true;
                    show([...data.errors, "Результат первоначальной операции всё ещё неизвестен. Проверьте оплату ещё раз."]);
                } else {
                    pendingRequest = null;
                    if (response.ok && !data.errors.length) amount.value = "";
                }
            } else if (response.ok && data.operation_status === "pending") {
                uncertain = true;
                show([
                    "Результат операции пока неизвестен. Она ещё может завершиться.",
                    pendingRequest ? "Проверьте оплату ещё раз или повторите ту же операцию." : "Проверьте оплату ещё раз."
                ]);
            } else if (response.ok && data.operation_status === "completed") {
                pendingRequest = null;
                amount.value = "";
                show([
                    data.message,
                    "Актуальная оплата загружена.",
                    answerVersion && "Перед сохранением ответов проверьте, не изменились ли данные анкеты в другом окне.",
                    !canChange && "Изменение оплаты этой анкеты недоступно."
                ]);
            } else if (canChange) {
                uncertain = true;
            }
        } catch {
            uncertain = true;
            show(["Не удалось подтвердить результат. Обновите оплату перед повторной операцией: изменение могло уже сохраниться."]);
        } finally {
            payment.dataset.canRetry = String(Boolean(pendingRequest));
            window.adminFinance.end(uncertain, "payment");
            if (!uncertain && canChange) amount.focus({
                preventScroll: true
            });
        }
    };
    payment.addEventListener("submit", event => {
        event.preventDefault();
        if (!canChange || window.adminFinance.blocked) return;
        const data = new FormData(payment);
        data.set("payment_action", event.submitter?.value || "set");
        if (answerVersion) data.set("answers_version", answerVersion.value);
        pendingRequest = data;
        send(endpoint, {
            method: "POST",
            body: data
        });
    });
    refresh.addEventListener("click", () => {
        const url = new URL(endpoint);
        url.searchParams.set("payment_status", "1");
        send(url, {
            method: "GET",
            headers: {
                "X-Payment-Version": payment.elements.payment_version.value
            }
        });
    });
    retry?.addEventListener("click", () => {
        if (!pendingRequest) return;
        send(endpoint, {
            method: "POST",
            body: pendingRequest
        });
    });
})();
