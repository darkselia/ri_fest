window.schemaControls = {
    desktop: window.matchMedia("(width >= 800px)"),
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

window.uploadContentFile = async (url, file, kind, csrf) => {
    const payload = new FormData();
    payload.set("file", file);
    payload.set("kind", kind);
    const response = await fetch(url, {
        method: "POST",
        body: payload,
        credentials: "same-origin",
        headers: {
            "X-CSRFToken": csrf
        }
    });
    let data;
    try {
        data = await response.json();
    } catch (_) {
        throw new Error("Не удалось загрузить файл. Проверьте права и соединение.");
    }
    if (!response.ok) throw new Error(data.error || "Не удалось загрузить файл.");
    return data;
};
