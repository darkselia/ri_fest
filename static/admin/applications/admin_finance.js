(() => {
    "use strict";
    let busy = null;
    let uncertain = null;
    const original = new WeakMap();
    const sync = () => {
        const payment = document.querySelector("[data-payment-form]");
        const fees = document.querySelector("[data-fees-container]");
        payment?.setAttribute("aria-busy", String(busy === "payment"));
        fees?.setAttribute("aria-busy", String(busy === "fees"));
        const paymentRefresh = payment?.querySelector("[data-payment-refresh]");
        const paymentRetry = payment?.querySelector("[data-payment-retry]");
        const feeRefresh = fees?.querySelector("[data-fee-refresh]");
        if (paymentRefresh) paymentRefresh.hidden = uncertain !== "payment";
        if (paymentRetry) paymentRetry.hidden = uncertain !== "payment" || payment.dataset.canRetry !== "true";
        if (feeRefresh) feeRefresh.hidden = uncertain !== "fees";
        document.querySelectorAll(
            "[data-payment-form] input:not([type='hidden']), [data-payment-form] button, " +
            "[data-fee-row] select, [data-fee-row] input, [data-fee-row] button, [data-fee-form] button, [data-fee-refresh], " +
            "button[form='application_form']"
        ).forEach(control => {
            if (!original.has(control)) original.set(control, control.disabled);
            const refreshOwner = control.matches("[data-payment-refresh], [data-payment-retry]") ? "payment" :
                control.matches("[data-fee-refresh]") ? "fees" : null;
            const readonly = control.closest("[data-payment-form]")?.dataset.readonly === "true";
            control.disabled = original.get(control) || readonly || Boolean(busy) ||
                Boolean(uncertain && refreshOwner !== uncertain);
        });
    };
    window.adminFinance = {
        begin(owner) {
            if (busy || (uncertain && uncertain !== owner)) return false;
            busy = owner;
            sync();
            return true;
        },
        end(unknown = false, owner = null) {
            busy = null;
            uncertain = unknown ? owner : null;
            sync();
        },
        get blocked() {
            return Boolean(busy || uncertain);
        },
        async request(url, options) {
            const response = await fetch(url, {
                ...options,
                headers: {
                    Accept: "application/json",
                    ...options.headers
                },
                credentials: "same-origin",
                cache: "no-store",
                signal: AbortSignal.timeout(15000)
            });
            if (response.redirected || !response.headers.get("Content-Type")?.includes("application/json")) {
                throw new Error("Unexpected response");
            }
            if (response.status === 408 || response.status >= 500) throw new Error("Uncertain result");
            return {
                response,
                data: await response.json()
            };
        },
        show(notice, messages) {
            if (!notice) return;
            notice.replaceChildren(...messages.filter(Boolean).map(message => {
                const line = document.createElement("p");
                line.textContent = message;
                return line;
            }));
        }
    };
    sync();
    document.addEventListener("submit", event => {
        if (event.target.id !== "application_form") return;
        if (busy || uncertain) {
            event.preventDefault();
            return;
        }
        busy = "answers";
        setTimeout(() => {
            if (event.defaultPrevented && busy === "answers") {
                busy = null;
                sync();
            }
        }, 0);
    }, true);
    window.addEventListener("pageshow", event => {
        if (event.persisted) {
            busy = null;
            sync();
        }
    });
})();
