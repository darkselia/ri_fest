window.initContentTables = document => document.querySelectorAll("[data-table]").forEach(table => {
    const expand = table.querySelector("[data-table-expand]");
    const dialog = document.createElement("dialog");
    if (expand && typeof dialog.showModal === "function") {
        dialog.className = "content-table-dialog";
        dialog.setAttribute("aria-label", "Таблица на весь экран");
        const bar = document.createElement("div");
        bar.className = "content-table-dialog__bar";
        const close = document.createElement("button");
        close.type = "button";
        close.className = "button button__outlined";
        close.textContent = "Закрыть";
        bar.append(close);
        dialog.append(bar);
        document.body.append(dialog);
        const placeholder = document.createElement("div");
        let previousOverflow = "";
        const saveScroll = () => [...table.querySelectorAll(".content-table__scroll")].map(element => ({
            element,
            left: element.scrollLeft,
            top: element.scrollTop
        }));
        const restoreScroll = positions => positions.forEach(({
            element,
            left,
            top
        }) => {
            element.scrollLeft = left;
            element.scrollTop = top;
        });
        expand.addEventListener("click", () => {
            const positions = saveScroll();
            placeholder.style.height = `${table.getBoundingClientRect().height}px`;
            table.before(placeholder);
            dialog.append(table);
            expand.hidden = true;
            previousOverflow = document.documentElement.style.overflow;
            document.documentElement.style.overflow = "hidden";
            try {
                dialog.showModal();
            } catch (_) {
                placeholder.replaceWith(table);
                document.documentElement.style.overflow = previousOverflow;
                expand.hidden = false;
                restoreScroll(positions);
                return;
            }
            restoreScroll(positions);
            close.focus();
        });
        close.addEventListener("click", () => dialog.close());
        dialog.addEventListener("close", () => {
            const positions = saveScroll();
            placeholder.replaceWith(table);
            document.documentElement.style.overflow = previousOverflow;
            expand.hidden = false;
            restoreScroll(positions);
            expand.focus();
        });
        expand.hidden = false;
    }
    const tabs = table.querySelector("[data-table-tabs]");
    if (!tabs) return;
    const buttons = [...tabs.querySelectorAll("[data-table-tab]")];
    const sheets = [...table.querySelectorAll("[data-table-sheet]")];
    const pending = new WeakSet();
    const select = async index => {
        buttons.forEach((button, i) => button.setAttribute("aria-pressed", String(i === index)));
        sheets.forEach((sheet, i) => {
            sheet.hidden = i !== index;
        });
        const sheet = sheets[index];
        if (!sheet.dataset.tableUrl || pending.has(sheet)) return;
        const content = sheet.querySelector("[data-table-content]");
        pending.add(sheet);
        content.setAttribute("role", "status");
        content.textContent = "Загрузка листа…";
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30000);
        let unavailable = false;
        let serverError = false;
        try {
            const response = await fetch(sheet.dataset.tableUrl, {
                credentials: "same-origin",
                signal: controller.signal
            });
            unavailable = response.redirected || [401, 403, 404].includes(response.status);
            serverError = !response.ok && !unavailable;
            if (unavailable || !response.ok) throw new Error("load failed");
            content.innerHTML = await response.text();
            content.removeAttribute("role");
            delete sheet.dataset.tableUrl;
        } catch (_) {
            const inPreview = document.defaultView.frameElement?.hasAttribute("data-preview-frame");
            if (unavailable) {
                content.textContent = inPreview ?
                    "Лист недоступен. Закройте и снова откройте предпросмотр или войдите заново. " :
                    "Лист недоступен. Обновите страницу или войдите заново. ";
            } else if (controller.signal.aborted) {
                content.textContent = "Загрузка листа заняла слишком много времени. Проверьте соединение. ";
            } else {
                content.textContent = serverError ?
                    "Не удалось загрузить лист. Попробуйте ещё раз. " :
                    "Не удалось загрузить лист. Проверьте соединение. ";
            }
            if (!unavailable || !inPreview) {
                const retry = document.createElement("button");
                retry.type = "button";
                retry.className = "button button__outlined";
                retry.textContent = unavailable ? "Обновить страницу" : "Повторить";
                retry.addEventListener("click", () => unavailable ? document.defaultView.location.reload() : select(index));
                content.append(retry);
            }
        } finally {
            clearTimeout(timer);
            pending.delete(sheet);
        }
    };
    buttons.forEach((button, index) => button.addEventListener("click", () => select(index)));
    select(0);
    tabs.hidden = false;
});
window.initContentTables(document);
