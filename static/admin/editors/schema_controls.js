window.schemaControls = {
    desktop: window.matchMedia("(width >= 800px)"),
    moveItem(list, from, to) {
        list.splice(to, 0, list.splice(from, 1)[0]);
    },
    async request(url, options, read) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30000);
        try {
            const response = await fetch(url, {
                ...options,
                signal: controller.signal
            });
            return await read(response);
        } catch (error) {
            if (controller.signal.aborted) throw new Error("Запрос занял слишком много времени. Повторите попытку.");
            if (error instanceof TypeError) throw new Error("Не удалось выполнить запрос. Проверьте соединение и повторите попытку.");
            throw error;
        } finally {
            clearTimeout(timer);
        }
    },
    previewTheme(dialog) {
        const select = dialog.querySelector("[data-preview-theme]");
        const frame = dialog.querySelector("iframe");
        const apply = () => frame.contentDocument?.documentElement.classList.toggle("dark", select.value === "dark");
        select.addEventListener("change", apply);
        frame.addEventListener("load", apply);
    },
    button(template, label, action, disabled = false) {
        const button = template.content.firstElementChild.cloneNode(true);
        button.querySelector("[data-button-label]").textContent = label;
        button.type = "button";
        button.disabled = disabled;
        button.addEventListener("click", action);
        return button;
    },
    sizeError(form) {
        const encoder = new TextEncoder();
        const field = form.elements.namedItem("schema") || form.elements.namedItem("blocks");
        if (field && encoder.encode(field.value).length > 1000000) {
            return "Данные редактора превышают 1 МБ. Сократите содержимое и повторите сохранение.";
        }
        const encoded = new URLSearchParams(new FormData(form)).toString();
        if (encoder.encode(encoded).length > 2000000) {
            return "Форма слишком большая для сохранения. Сократите содержимое и повторите попытку.";
        }
        return "";
    },
    validObject(value) {
        return value !== null && typeof value === "object" && !Array.isArray(value);
    },
    validFields(item, fields, types) {
        return fields.every(name => item[name] === undefined || types.includes(typeof item[name]));
    },
    validBlocks(blocks) {
        return blocks.every(block => this.validObject(block) && typeof block.kind === "string" &&
            this.validFields(block, ["title", "text", "description"], ["string"]) &&
            this.validFields(block, ["visible"], ["boolean"]) && ["file_id", "festival_id", "image_height"].every(name => block[name] == null || ["string", "number"].includes(typeof block[name])));
    },
    validSchema(rows) {
        const validNested = item => this.validObject(item) &&
            this.validFields(item, ["label"], ["string"]) &&
            this.validFields(item, ["is_active", "is_opt_out"], ["boolean"]) &&
            this.validFields(item, ["price", "amount"], ["string", "number"]) &&
            (item.id == null || ["string", "number"].includes(typeof item.id)) && ["ends_on", "service_date"].every(name => item[name] == null || typeof item[name] === "string");
        return rows.every(row => this.validObject(row) && typeof row.field_type === "string" &&
            this.validFields(row, ["label", "help_text"], ["string"]) &&
            this.validFields(row, ["is_active", "is_required", "in_application_name"], ["boolean"]) &&
            (row.id == null || ["string", "number"].includes(typeof row.id)) && ["options", "services", "fee_periods"].every(name => row[name] === undefined ||
                (Array.isArray(row[name]) && row[name].every(validNested))));
    },
    guardArray(field, root, resume, editable = true, validate = () => true) {
        const validData = value => {
            try {
                const data = JSON.parse(value || "[]");
                return Array.isArray(data) && validate(data);
            } catch {
                return false;
            }
        };
        if (validData(field.value)) return true;

        const content = root.querySelector(":scope > div");
        const notice = document.createElement("div");
        notice.className = "p-4";
        const message = document.createElement("p");
        message.className = "schema-notice schema-notice--error";
        message.setAttribute("role", "alert");
        message.textContent = "Не удалось открыть данные редактора: они повреждены или имеют неверный формат. Сохранение заблокировано. Скопируйте исходные данные и обратитесь к администратору. Исправьте структуру массива JSON; пустой массив [] заменит все элементы после сохранения.";
        const label = document.createElement("label");
        label.className = "schema-control";
        label.textContent = "Исходные данные";
        const source = document.createElement("textarea");
        source.className = "border border-base-200 bg-white dark:bg-base-900 dark:border-base-700 rounded-default px-3 py-2 w-full text-important";
        source.rows = 8;
        source.value = field.value;
        source.readOnly = !editable;
        label.append(source);
        notice.append(message, label);
        const blockSubmit = event => {
            event.preventDefault();
            event.stopImmediatePropagation();
            message.focus();
        };
        message.tabIndex = -1;
        field.form.addEventListener("submit", blockSubmit, true);
        if (editable) {
            const restore = document.createElement("button");
            restore.type = "button";
            restore.className = "mt-4 border border-base-200 dark:border-base-700 rounded-default px-3 py-2";
            restore.textContent = "Применить исправленные данные";
            restore.addEventListener("click", () => {
                if (!source.value || !validData(source.value)) {
                    message.textContent = "Данные по-прежнему имеют неверный формат. Исправьте структуру массива JSON; пустой массив [] заменит все элементы после сохранения.";
                    return;
                }
                field.value = source.value;
                field.form.removeEventListener("submit", blockSubmit, true);
                content.hidden = false;
                notice.remove();
                resume();
                field.dispatchEvent(new Event("input", {
                    bubbles: true
                }));
            });
            notice.append(restore);
        }
        content.hidden = true;
        root.open = true;
        const blockCount = root.querySelector("[data-block-count]");
        const schemaCount = root.querySelector("[data-schema-count]");
        if (blockCount) blockCount.textContent = "ошибка";
        if (schemaCount) schemaCount.textContent = "(ошибка)";
        root.querySelector("summary").after(notice);
        return false;
    },
    caption(text, required = false) {
        const caption = document.createElement("span");
        caption.textContent = text;
        if (required) {
            const star = document.createElement("span");
            star.className = "text-red-600 dark:text-red-400";
            star.textContent = " *";
            caption.append(star);
        }
        return caption;
    },
    icon(button, label, icon) {
        const symbol = button.querySelector(".material-symbols-outlined");
        symbol.textContent = icon;
        symbol.hidden = false;
        symbol.setAttribute("aria-hidden", "true");
        const caption = button.querySelector("[data-button-label]");
        if (caption) caption.hidden = true;
        button.classList.add("schema-editor-icon");
        button.setAttribute("aria-label", label);
        button.title = label;
        return button;
    },
    cardDisclosure(card, toggle, open, label) {
        for (const field of [...card.children].slice(1)) field.hidden = !open;
        toggle.setAttribute("aria-expanded", String(open));
        this.icon(toggle, `${open ? "Свернуть" : "Раскрыть"} ${label}`, open ? "expand_less" : "expand_more");
        card.firstElementChild.classList.toggle("schema-card__title--open", open);
    },
    visibility(card, visible, button, item) {
        card.classList.toggle("schema-card--hidden", !visible);
        if (button) this.icon(button, `${visible ? "Скрыть" : "Показать"} ${item}`, visible ? "visibility" : "visibility_off");
    },
};

window.uploadContentFile = async (url, file, kind, csrf, signal) => {
    if (file.size > 20 * 1024 * 1024) {
        throw new Error("Размер файла не должен превышать 20 МБ.");
    }
    const payload = new FormData();
    payload.set("file", file);
    payload.set("kind", kind);
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener("abort", abort, {
        once: true
    });
    if (signal?.aborted) abort();
    let timedOut = false;
    const timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
    }, 120000);
    try {
        const response = await fetch(url, {
            method: "POST",
            body: payload,
            credentials: "same-origin",
            signal: controller.signal,
            headers: {
                "X-CSRFToken": csrf
            }
        });
        if (response.status === 413) {
            throw new Error("Файл слишком большой для сервера. Уменьшите файл или обратитесь к администратору.");
        }
        let data;
        try {
            data = await response.json();
        } catch (error) {
            if (controller.signal.aborted) throw error;
            throw new Error("Не удалось получить результат загрузки. Проверьте раздел «Файлы»: файл мог сохраниться.");
        }
        if (!response.ok) throw new Error(data.error || "Не удалось загрузить файл.");
        return data;
    } catch (error) {
        if (controller.signal.aborted) {
            throw new Error(`${timedOut ? "Загрузка заняла слишком много времени" : "Загрузка отменена"}. Файл мог сохраниться в разделе «Файлы».`);
        }
        if (error instanceof TypeError) {
            throw new Error("Не удалось загрузить файл. Проверьте соединение: файл мог сохраниться в разделе «Файлы».");
        }
        throw error;
    } finally {
        clearTimeout(timer);
        signal?.removeEventListener("abort", abort);
    }
};

document.addEventListener("DOMContentLoaded", () => {
    for (const id of ["page_form", "festival_form"]) {
        const form = document.getElementById(id);
        form?.addEventListener("submit", event => {
            const error = window.schemaControls.sizeError(form);
            if (!error) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            window.alert(error + " Введённые данные остались в редакторе.");
        }, true);
    }
});
