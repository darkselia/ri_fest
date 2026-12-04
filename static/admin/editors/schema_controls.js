window.schemaControls = {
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
