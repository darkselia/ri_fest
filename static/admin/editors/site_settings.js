window.addEventListener("load", () => {
    const uploads = new Set();
    document.getElementById("sitesettings_form").addEventListener("submit", event => {
        if (!uploads.size) return;
        event.preventDefault();
        window.alert("Дождитесь завершения загрузки файла.");
    });
    document.querySelectorAll("[data-site-image-select]").forEach((container) => {
        const select = container.querySelector("select");
        const preview = container.querySelector("[data-site-image-preview]");
        const empty = container.querySelector("[data-site-image-empty]");
        const upload = container.querySelector("[data-site-image-upload]");
        const clear = container.querySelector("[data-site-image-clear]");
        const file = container.querySelector("[data-site-image-file]");
        const cancel = container.parentElement.querySelector("[data-site-image-cancel]");
        const status = container.nextElementSibling;
        const addLink = document.getElementById(`add_${select.id}`);
        let job = null;
        const cancelUpload = () => {
            if (!job) return;
            const current = job;
            job = null;
            uploads.delete(current);
            current.controller.abort();
            upload.disabled = false;
            cancel.hidden = true;
            file.value = "";
            status.textContent = "Загрузка отменена. Файл мог сохраниться в разделе «Файлы».";
        };
        const refresh = () => {
            if (job && select.value !== job.value) cancelUpload();
            const id = select.value;
            preview.hidden = !id;
            empty.hidden = Boolean(id);
            clear.hidden = !id || select.disabled;
            if (id) preview.src = container.dataset.previewTemplate.replace("/0/preview/", `/${id}/preview/`);
        };
        preview.addEventListener("error", () => {
            preview.hidden = true;
            empty.hidden = false;
        });
        if (typeof window.django?.jQuery === "function") window.django.jQuery(select).on("change", refresh);
        else select.addEventListener("change", refresh);
        cancel.addEventListener("click", cancelUpload);
        if (addLink && !select.disabled) {
            upload.hidden = false;
            upload.addEventListener("click", () => file.click());
            file.addEventListener("change", async event => {
                event.stopImmediatePropagation();
                if (!file.files.length) return;
                const current = {
                    controller: new AbortController(),
                    value: select.value
                };
                job = current;
                uploads.add(current);
                upload.disabled = true;
                cancel.hidden = false;
                status.textContent = "Загружаем файл…";
                try {
                    const data = await window.uploadContentFile(container.dataset.uploadUrl, file.files[0], "image",
                        document.querySelector('#sitesettings_form [name="csrfmiddlewaretoken"]').value, current.controller.signal);
                    if (job !== current) return;
                    job = null;
                    uploads.delete(current);
                    document.querySelectorAll("[data-site-image-select] select:not(:disabled)").forEach(other => {
                        other.add(new Option(data.name, data.id));
                    });
                    select.value = String(data.id);
                    select.dispatchEvent(new Event("change", {
                        bubbles: true
                    }));
                    status.textContent = "Файл добавлен в раздел «Файлы».";
                } catch (error) {
                    if (job !== current) return;
                    status.textContent = error.message || "Не удалось загрузить файл.";
                } finally {
                    if (!job || job === current) {
                        if (job === current) job = null;
                        uploads.delete(current);
                        upload.disabled = false;
                        cancel.hidden = true;
                        file.value = "";
                    }
                }
            }, true);
        }
        clear.addEventListener("click", () => {
            select.value = "";
            select.dispatchEvent(new Event("change", {
                bubbles: true
            }));
        });
        refresh();
    });

    const linkSorters = {};
    window.riSiteLinkSort = (prefix, index, position) => linkSorters[prefix]?.(Number(index), position);
    document.querySelectorAll("[data-link-editor]").forEach((section) => {
        const formset = section.querySelector(".formset");
        const outline = section.querySelector("[data-link-outline]");
        const template = section.querySelector("[data-link-outline-template]");
        const prefix = JSON.parse(formset.dataset.inlineFormset).options.prefix;
        let rows = [...formset.querySelectorAll(":scope > .form-group:not(.empty-form)")];
        rows = rows.filter(row => {
            if (!row.querySelector('[name$="-DELETE"]')?.checked) return true;
            row.hidden = true;
            return false;
        });
        let selected = rows.find(row => row.querySelector(".errorlist")) || rows[0];

        const updatePositions = () => rows.forEach((row, index) => {
            const field = row.querySelector('[name$="-position"]');
            if (field) field.value = index;
        });
        const moveRow = (row, target) => {
            const index = rows.indexOf(row);
            if (index < 0 || target < 0 || target >= rows.length || target === index) return false;
            window.schemaControls.moveItem(rows, index, target);
            selected = row;
            updatePositions();
            render();
            return true;
        };
        linkSorters[prefix] = (index, position) => {
            if (rows[index] && index !== position) moveRow(rows[index], position);
        };
        const render = () => {
            outline.replaceChildren();
            rows.forEach((row, index) => {
                const page = row.querySelector('[name$="-page"]');
                const url = row.querySelector('[name$="-url"]');
                const visibleField = row.querySelector('[name$="-visible"]');
                if (visibleField) visibleField.closest(".field-row")?.classList.add("site-links__field--hidden");
                const type = row.querySelector("[data-link-type]");
                if (page && url && type && !type.dataset.ready) {
                    const typeControl = row.querySelector("[data-link-type-container]");
                    type.dataset.ready = "true";
                    typeControl.hidden = false;
                    const pageLocked = page.disabled;
                    type.value = url.value ? "url" : "page";
                    if (pageLocked && page.value) type.disabled = true;
                    else if (pageLocked) {
                        type.querySelector('[value="page"]').remove();
                        type.value = "url";
                    }
                    const updateType = () => {
                        const isPage = type.value === "page";
                        page.closest(".field-row").classList.toggle("site-links__field--hidden", !isPage);
                        url.closest(".field-row").classList.toggle("site-links__field--hidden", isPage);
                        page.disabled = pageLocked || !isPage;
                        url.disabled = isPage;
                    };
                    type.addEventListener("change", updateType);
                    updateType();
                }
                row.classList.toggle("site-links__row--inactive", row !== selected);
                row.style.order = String(index * 2 + 1);
                const item = template.content.firstElementChild.cloneNode(true);
                item.style.order = String(index * 2);
                item.setAttribute("x-sort:item", JSON.stringify(index));
                const choose = item.querySelector("[data-link-select]");
                const title = row.querySelector('[name$="-title"]');
                const visible = row.querySelector('[name$="-visible"]');
                const visibilityButton = row.querySelector("[data-link-visibility]");
                window.schemaControls.visibility(row.querySelector(".schema-card"),
                    visible ? visible.checked : row.dataset.originalVisible === "true", visibilityButton, "ссылку");
                item.querySelector(".schema-outline__number").textContent = index + 1;
                item.querySelector(".schema-outline__summary").textContent = title ? (title.value || "Без названия") : (row.dataset.originalTitle || "Без названия");
                const note = item.querySelector("[data-link-hidden]");
                note.hidden = visible ? visible.checked : row.dataset.originalVisible !== "false";
                note.textContent = "Скрыта";
                choose.setAttribute("aria-pressed", String(row === selected));
                if (window.matchMedia("(width < 800px)").matches) choose.setAttribute("aria-expanded", String(row === selected));
                const toggle = () => {
                    selected = window.matchMedia("(width < 800px)").matches && selected === row ? null : row;
                    render();
                };
                choose.addEventListener("click", toggle);
                const toggleButton = item.querySelector("[data-link-toggle]");
                toggleButton.setAttribute("aria-expanded", String(row === selected));
                toggleButton.setAttribute("aria-label", row === selected ? "Свернуть ссылку" : "Раскрыть ссылку");
                toggleButton.querySelector("span").textContent = row === selected ? "expand_less" : "expand_more";
                toggleButton.addEventListener("click", toggle);
                if (section.dataset.editable !== "true") {
                    item.querySelector("[data-link-drag]").remove();
                    outline.append(item);
                    return;
                }
                const move = (target) => {
                    if (moveRow(row, target)) outline.children[target]?.querySelector("[data-link-drag]")?.focus();
                };
                item.querySelector("[data-link-drag]").addEventListener("keydown", event => {
                    if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
                    event.preventDefault();
                    move(index + (event.key === "ArrowUp" ? -1 : 1));
                });
                outline.append(item);
            });
        };
        section.querySelector("[data-link-add]")?.addEventListener("click", () => formset.querySelector(".add-row").click());
        formset.addEventListener("click", event => {
            const visibilityButton = event.target.closest("[data-link-visibility]");
            if (visibilityButton) {
                const checkbox = visibilityButton.closest(".form-group").querySelector('[name$="-visible"]');
                checkbox.checked = !checkbox.checked;
                checkbox.dispatchEvent(new Event("change", {
                    bubbles: true
                }));
                return;
            }
            const deleteButton = event.target.closest("[data-link-delete]");
            if (deleteButton) {
                const row = deleteButton.closest(".form-group");
                const checkbox = row.querySelector('[name$="-DELETE"]');
                checkbox.checked = true;
                row.hidden = true;
                rows = rows.filter(item => item !== row);
                if (selected === row) selected = rows[0];
                updatePositions();
                checkbox.dispatchEvent(new Event("change", {
                    bubbles: true
                }));
                return;
            }
            const button = event.target.closest("[data-link-move]");
            if (!button) return;
            const row = button.closest(".form-group");
            moveRow(row, rows.indexOf(row) + Number(button.dataset.linkMove));
        });
        formset.addEventListener("input", event => {
            if (event.target.matches('[name$="-title"]')) {
                const row = event.target.closest(".form-group");
                const index = rows.indexOf(row);
                const summary = outline.children[index]?.querySelector(".schema-outline__summary");
                if (summary) summary.textContent = event.target.value || "Без названия";
            }
        });
        formset.addEventListener("change", event => {
            if (event.target.matches('[name$="-visible"], [name$="-DELETE"]')) render();
        });
        formset.addEventListener("formsetGroup:added", event => {
            rows.push(event.detail.row);
            selected = event.detail.row;
            updatePositions();
            requestAnimationFrame(render);
        });
        document.addEventListener("formset:removed", event => {
            if (event.detail.formsetName !== prefix) return;
            rows = rows.filter(row => row.isConnected);
            if (!selected?.isConnected) selected = rows[0];
            updatePositions();
            render();
        });
        window.matchMedia("(width < 800px)").addEventListener("change", render);
        render();
    });
});
