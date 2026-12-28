document.addEventListener("DOMContentLoaded", function init() {
    const field = document.querySelector('[name="blocks"]');
    const outline = document.querySelector("[data-block-outline]");
    const editor = document.querySelector("[data-block-editor]");
    if (!field || !outline || !editor) return;
    if (!window.schemaControls.guardArray(field, document.getElementById("content-editor"), init, true, blocks => window.schemaControls.validBlocks(blocks))) return;
    const fileOptions = document.getElementById("block-file-options").content.querySelector("select");
    const festivalOptions = document.getElementById("block-festival-options").content.querySelector("select");
    const blocks = JSON.parse(field.value || "[]");
    const error = document.querySelector("[data-block-validation-error]")?.textContent.trim() || "";
    const errorBlock = blocks[Number(error.match(/Блок (\d+)/)?.[1]) - 1];
    let selected = errorBlock ?? blocks[0];
    const expanded = new WeakSet();
    if (selected) expanded.add(selected);
    const desktop = window.schemaControls.desktop;
    const types = {
        text: "Текст",
        image: "Изображение",
        file: "Файл",
        table: "Таблица",
        festival: "Фестиваль"
    };
    const formats = document.getElementById("content-editor").dataset;
    const imageExtensions = new Set(formats.imageFormats.split(",").map(value => value.trim().toLowerCase()));
    const tableExtensions = new Set(formats.tableFormats.split(",").map(value => value.trim().toLowerCase()));
    const fileCompatible = (option, kind) => {
        const extensions = ["image", "festival"].includes(kind) ? imageExtensions : kind === "table" ? tableExtensions : null;
        if (!extensions) return true;
        const filename = (option.dataset.filename || "").toLowerCase();
        const dot = filename.lastIndexOf(".");
        return dot >= 0 && extensions.has(filename.slice(dot));
    };
    const uploads = new Map();
    const uploadNotice = document.querySelector("[data-page-upload-notice]");
    const cancelUpload = block => {
        const current = uploads.get(block);
        if (!current) return;
        uploads.delete(block);
        current.controller.abort();
        uploadNotice.textContent = "Загрузка отменена. Файл мог сохраниться в разделе «Файлы».";
    };
    document.getElementById("page_form").addEventListener("submit", event => {
        if (!uploads.size) return;
        event.preventDefault();
        window.alert("Дождитесь завершения загрузки файла.");
    });
    const save = () => {
        field.value = JSON.stringify(blocks);
        field.dispatchEvent(new Event("input", {
            bubbles: true
        }));
    };
    const button = (label, icon, action) => {
        const el = window.schemaControls.button(document.querySelector("[data-page-button]"), label, action);
        el.setAttribute("aria-label", label);
        el.title = label;
        if (icon) {
            window.schemaControls.icon(el, label, icon);
        }
        return el;
    };
    const blockCard = document.querySelector("[data-block-card]");
    const blockFields = document.querySelector("[data-block-fields]");
    const blockRow = document.querySelector("[data-block-row]");
    const textWidget = document.querySelector("[data-page-text-widget]");
    // Unfold looks up the same toolbar template for every Trix editor.
    const toolbar = textWidget.content.querySelector("#trix-toolbar");
    if (toolbar) textWidget.before(toolbar);
    const dragHandle = () => {
        const handle = button("Перетащите блок", "drag_indicator", () => {});
        handle.classList.add("schema-drag");
        handle.setAttribute("data-drag-handle", "");
        handle.tabIndex = -1;
        return handle;
    };
    window.riPageBlockSort = (index, position) => {
        const from = Number(index);
        if (!Number.isInteger(from) || !Number.isInteger(position)) return;
        if (from < 0 || from >= blocks.length || position < 0 || position >= blocks.length || from === position) return;
        window.schemaControls.moveItem(blocks, from, position);
        selected = blocks[position];
        save();
        requestAnimationFrame(render);
    };

    function render() {
        if (window.django?.jQuery?.fn.select2) {
            window.django.jQuery(editor).find(".select2-hidden-accessible").select2("destroy");
        }
        document.querySelector("[data-block-count]").textContent = blocks.length;
        outline.replaceChildren();
        editor.replaceChildren();
        blocks.forEach((block, index) => {
            const label = block.title || "Без названия";
            if (!desktop.matches) {
                const open = expanded.has(block);
                const item = blockCard.content.firstElementChild.cloneNode(true);
                const title = item.firstElementChild;
                const summary = title.querySelector(".schema-card__summary");
                summary.textContent = label;
                title.querySelector("[data-card-number]").textContent = index + 1;
                title.querySelector(".schema-card__type").textContent = types[block.kind];
                title.querySelector(".schema-hidden-note").hidden = block.visible;
                item.dataset.blockIndex = index;
                item.setAttribute("x-sort:item", JSON.stringify(index));
                const toggle = button("Раскрыть блок", "expand_more", () => {
                    if (open) expanded.delete(block);
                    else {
                        expanded.add(block);
                        selected = block;
                    }
                    render();
                    editor.querySelector(`[data-block-index="${index}"] [aria-expanded]`)?.focus();
                });
                title.prepend(toggle, dragHandle());
                window.schemaControls.cardDisclosure(item, toggle, open, "блок");
                window.schemaControls.visibility(item, block.visible, null, "блок");
                editor.append(item);
                if (open) renderFields(item, block, index, summary);
                return;
            }

            const row = blockRow.content.firstElementChild.cloneNode(true);
            row.dataset.blockIndex = index;
            row.setAttribute("x-sort:item", JSON.stringify(index));
            const choose = row.querySelector(".schema-outline__choose");
            choose.setAttribute("aria-pressed", String(block === selected));
            row.querySelector(".schema-outline__number").textContent = index + 1;
            const summary = row.querySelector(".schema-outline__summary");
            summary.textContent = label;
            row.querySelector(".schema-outline__type").textContent = types[block.kind];
            row.querySelector(".schema-hidden-note").hidden = block.visible;
            choose.addEventListener("click", () => {
                selected = block;
                render();
                outline.querySelector(`[data-block-index="${index}"] .schema-outline__choose`)?.focus();
            });
            choose.before(dragHandle());
            outline.append(row);
            if (block === selected) {
                const card = blockCard.content.firstElementChild.cloneNode(true);
                editor.append(card);
                renderFields(card, block, index, summary);
            }
        });
    }

    function renderFields(card, block, index, titleSummary) {
        card.append(blockFields.content.cloneNode(true));
        if (block === errorBlock) {
            const notice = card.querySelector("[data-block-error]");
            notice.hidden = false;
            notice.textContent = error;
        }

        function bind(control, key) {
            control.value = block[key] ?? "";
            control.addEventListener("input", () => {
                block[key] = control.value;
                save();
                if (key === "title") titleSummary.textContent = block.title || "Без названия";
            });
            return control;
        }
        bind(card.querySelector('[data-field="title"]'), "title");
        const kind = card.querySelector('[data-field="kind"]');
        kind.value = block.kind;
        kind.addEventListener("change", () => {
            cancelUpload(block);
            block.kind = kind.value;
            if (block.file_id && ["image", "file", "table", "festival"].includes(block.kind)) {
                const option = [...fileOptions.options].find(item => item.value === String(block.file_id));
                if (!option || !fileCompatible(option, block.kind)) block.file_id = "";
            }
            save();
            render();
        });
        if (["text", "festival"].includes(block.kind)) {
            const text = textWidget.content.cloneNode(true);
            const value = text.querySelector('input[type="hidden"]');
            const wysiwyg = text.querySelector("trix-editor");
            const wrapper = card.querySelector("[data-text-fields]");
            wrapper.hidden = false;
            value.id = `page-block-text-${index}`;
            value.value = block.text || "";
            value.removeAttribute("name");
            wysiwyg.setAttribute("input", value.id);
            wysiwyg.setAttribute("aria-label", "Текст");
            wysiwyg.addEventListener("trix-file-accept", event => event.preventDefault());
            wysiwyg.addEventListener("trix-change", () => {
                block.text = value.value;
                save();
            });
            wrapper.append(text);
        }
        let fileSelect = null;
        if (["image", "file", "table", "festival"].includes(block.kind)) {
            const fileFields = card.querySelector("[data-file-fields]");
            fileFields.hidden = false;
            fileSelect = fileOptions.cloneNode(true);
            fileSelect.hidden = false;
            fileSelect.id = `page-block-file-${index}`;
            const fileLabel = card.querySelector("[data-block-file-label]");
            fileLabel.id = `${fileSelect.id}-label`;
            fileSelect.setAttribute("aria-labelledby", fileLabel.id);
            if (block.kind !== "festival") fileSelect.setAttribute("aria-required", "true");
            if (block.kind === "festival") fileLabel.textContent = "Изображение афиши (необязательно)";
            card.querySelector("[data-file-select]").replaceWith(fileSelect);
            [...fileSelect.options].forEach(option => {
                if (option.value && !fileCompatible(option, block.kind)) option.remove();
            });
            fileSelect.value = block.file_id ?? "";
            const uploadUrl = document.querySelector("[data-content-upload-url]")?.dataset.contentUploadUrl;
            if (uploadUrl) {
                const upload = card.querySelector("[data-upload]");
                if (["image", "festival"].includes(block.kind)) upload.accept = formats.imageFormats;
                if (block.kind === "table") upload.accept = formats.tableFormats;
                const uploadButton = button("Загрузить с устройства", "upload_file", () => upload.click());
                card.querySelector("[data-upload-button]").replaceWith(uploadButton);
                const status = card.querySelector("[data-upload-status]");
                if (uploads.has(block)) {
                    uploadButton.disabled = true;
                    status.textContent = "Загружаем файл…";
                    status.after(button("Отменить загрузку", null, () => {
                        cancelUpload(block);
                        render();
                    }));
                }
                upload.addEventListener("change", async event => {
                    event.stopImmediatePropagation();
                    if (!upload.files.length) return;
                    const file = upload.files[0];
                    const job = {
                        controller: new AbortController(),
                        kind: block.kind
                    };
                    uploads.set(block, job);
                    uploadNotice.textContent = "";
                    render();
                    try {
                        const data = await window.uploadContentFile(uploadUrl, file, job.kind === "festival" ? "image" : job.kind,
                            document.querySelector('#page_form [name="csrfmiddlewaretoken"]').value, job.controller.signal);
                        if (uploads.get(block) !== job || !blocks.includes(block) || block.kind !== job.kind) return;
                        uploads.delete(block);
                        const option = new Option(data.name, data.id);
                        option.dataset.filename = file.name;
                        fileOptions.add(option);
                        block.file_id = String(data.id);
                        save();
                        uploadNotice.textContent = "Файл добавлен в раздел «Файлы» и выбран для блока.";
                        render();
                    } catch (error) {
                        if (uploads.get(block) !== job) return;
                        uploads.delete(block);
                        uploadNotice.textContent = error.message || "Не удалось загрузить файл.";
                        render();
                    } finally {
                        if (uploads.get(block) === job) uploads.delete(block);
                    }
                }, true);
            }
            const description = card.querySelector("[data-image-description]");
            description.hidden = !["image", "festival"].includes(block.kind);
            if (block.kind === "festival") description.firstChild.textContent = "Адрес фестиваля";
            bind(description.querySelector("input"), "description");
            const height = card.querySelector("[data-image-height]");
            height.hidden = block.kind !== "image";
            bind(height.querySelector("input"), "image_height");
        }
        if (block.kind === "festival") {
            const container = card.querySelector("[data-festival-fields]");
            container.hidden = false;
            const festival = festivalOptions.cloneNode(true);
            festival.hidden = false;
            festival.removeAttribute("id");
            card.querySelector("[data-festival-select]").replaceWith(bind(festival, "festival_id"));
            const countTemplate = card.querySelector("[data-count-template-select]");
            const countLabel = card.querySelector("[data-count-template-label]");
            const options = document.querySelector("[data-count-template-options]").content.querySelectorAll("option");
            const updateTemplates = () => {
                const available = [...options].filter(option => option.dataset.festivalId === festival.value);
                countTemplate.replaceChildren(new Option("Выберите шаблон", ""),
                    ...available.map(option => option.cloneNode(true)));
                if (!available.some(option => option.value === String(block.count_template_id))) {
                    block.count_template_id = available.length === 1 ? available[0].value : null;
                }
                countTemplate.value = block.count_template_id || "";
                countLabel.hidden = !festival.value;
                countTemplate.disabled = !available.length;
                countTemplate.setAttribute("aria-required", String(available.length > 0));
            };
            bind(countTemplate, "count_template_id");
            updateTemplates();
            festival.addEventListener("change", () => {
                updateTemplates();
                save();
            });
        }
        const tools = card.querySelector(".schema-card__tools");
        const visibility = button("Видимость блока", null, () => {
            block.visible = !block.visible;
            save();
            render();
        });
        window.schemaControls.visibility(card, block.visible, visibility, "блок");
        tools.append(
            visibility,
            button("Дублировать блок", "content_copy", () => {
                const copy = {
                    ...block
                };
                blocks.splice(index + 1, 0, copy);
                selected = copy;
                expanded.add(copy);
                save();
                render();
            }),
            button("Удалить блок", "delete", () => {
                cancelUpload(block);
                blocks.splice(index, 1);
                if (selected === block) selected = blocks[Math.max(0, index - 1)];
                save();
                render();
            })
        );
        if (fileSelect) {
            const selectFile = () => {
                if (String(block.file_id ?? "") === fileSelect.value) return;
                const wasUploading = uploads.has(block);
                cancelUpload(block);
                block.file_id = fileSelect.value;
                save();
                if (wasUploading) render();
            };
            if (typeof window.django?.jQuery === "function") {
                const widget = window.django.jQuery(fileSelect);
                if (window.django.jQuery.fn?.djangoCustomSelect2) {
                    widget.djangoCustomSelect2();
                    const selection = fileSelect.nextElementSibling?.querySelector(".select2-selection");
                    selection?.setAttribute("aria-label", "Файл");
                    if (block.kind !== "festival") selection?.setAttribute("aria-required", "true");
                }
                widget.on("change", selectFile);
            } else fileSelect.addEventListener("change", selectFile);
        }
    }
    document.querySelector("[data-block-add]").addEventListener("click", () => {
        const block = {
            kind: "text",
            title: "",
            text: "",
            description: "",
            visible: true
        };
        blocks.push(block);
        selected = block;
        expanded.add(block);
        save();
        render();
    });
    document.querySelector("[data-page-copy]")?.addEventListener("click", async event => {
        const trigger = event.currentTarget;
        const source = document.querySelector("[data-page-copy-source]");
        const url = source.value;
        if (!url || trigger.disabled) return;
        trigger.disabled = true;
        source.disabled = true;
        try {
            const data = await window.schemaControls.request(url, {
                credentials: "same-origin"
            }, response => {
                if (!response.ok) throw new Error();
                return response.json();
            });
            if (blocks.length + data.blocks.length > 200) throw new Error();
            blocks.push(...data.blocks);
            selected = data.blocks[0] ?? selected;
            if (selected) expanded.add(selected);
            save();
            render();
        } catch (error) {
            window.alert(error.message || "Не удалось скопировать блоки. Проверьте доступ и количество блоков.");
        } finally {
            trigger.disabled = false;
            source.disabled = false;
        }
    });
    const preview = document.querySelector("[data-page-preview]");
    const dialog = document.getElementById("page-preview");
    window.schemaControls.previewTheme(dialog);
    dialog.querySelector("iframe").addEventListener("load", event => {
        const doc = event.currentTarget.contentDocument;
        window.initContentTables(doc);
        doc.addEventListener("click", click => {
            if (click.target.closest("a")) click.preventDefault();
        });
    });
    let previewVersion = 0;
    dialog.addEventListener("cancel", () => {
        previewVersion += 1;
    });
    preview.addEventListener("click", async () => {
        if (uploads.size) {
            window.alert("Дождитесь завершения загрузки файла.");
            return;
        }
        save();
        const sizeError = window.schemaControls.sizeError(document.getElementById("page_form"));
        if (sizeError) {
            window.alert(sizeError + " Введённые данные остались в редакторе.");
            return;
        }
        const requestVersion = ++previewVersion;
        const wasOpen = dialog.open;
        const payload = new FormData(document.getElementById("page_form"));
        payload.set("blocks", JSON.stringify(blocks));
        try {
            const html = await window.schemaControls.request(document.querySelector("[data-page-preview-url]").dataset.pagePreviewUrl, {
                method: "POST",
                body: payload,
                credentials: "same-origin"
            }, async response => {
                const html = response.status === 413 ? "Данные слишком большие для сервера. Сократите содержимое и повторите предпросмотр." : await response.text();
                if (!response.ok) throw new Error(html);
                return html;
            });
            if (requestVersion !== previewVersion || (wasOpen && !dialog.open)) return;
            dialog.querySelector("iframe").srcdoc = html;
            if (!dialog.open) dialog.showModal();
        } catch (error) {
            if (requestVersion !== previewVersion || (wasOpen && !dialog.open)) return;
            window.alert(error.message || "Не удалось открыть предпросмотр. Проверьте соединение.");
        }
    });
    dialog.querySelector("[data-preview-close]").onclick = () => {
        previewVersion += 1;
        dialog.close();
    };
    desktop.addEventListener("change", render);
    render();
});
