document.querySelectorAll('select[name="balance"], select[name="application_status"]').forEach(select => {
    select.dataset.minimumResultsForSearch = "-1";
});

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#filter-form details:has(input:checked)").forEach(details => {
        if (!details.closest(".application-filter-group")) details.open = true;
    });
    document.querySelectorAll(".application-filter-group .admin-filter-choice").forEach(details => {
        const value = details.querySelector("[data-filter-value]");
        if (!value) return;

        const updateSummary = () => {
            const selected = [...details.querySelectorAll("input:checked")];
            const label = selected.length > 1 ?
                `Выбрано: ${selected.length}` :
                selected.length === 1 ?
                selected[0].closest("label").textContent.trim() :
                "Все";
            const active = label !== "Все";
            value.textContent = label;
            value.title = label;
            value.classList.toggle("application-filter-group__value--active", active);
        };
        details.addEventListener("change", event => {
            if (event.target.matches('input[type="checkbox"], input[type="radio"]')) updateSummary();
        });
    });
    if (document.body.matches(".app-applications.model-application")) {
        const form = document.getElementById("filter-form");
        if (form) {
            const applyFilter = () => form.requestSubmit();
            if (window.django?.jQuery) {
                window.django.jQuery(form).on("change", "select, input[type=checkbox]", applyFilter);
            } else {
                form.addEventListener("change", applyFilter);
            }
        }
        const festival = document.querySelector('select[name="festival__id__exact"]');
        const template = document.querySelector('select[name="application_template"]');
        if (festival) {
            let resettingFestival = false;
            const resetFestivalFilters = event => {
                if (event.target !== festival && event.target !== template) return;
                event.stopImmediatePropagation();
                event.stopPropagation();
                if (resettingFestival) return;
                resettingFestival = true;

                const current = new URL(window.location.href);
                const params = new URLSearchParams();
                if (festival.value) {
                    params.set(festival.name, festival.value);
                }

                if (event.target === template && template.value) params.set(template.name, template.value);
                const query = params.toString();
                window.location.assign(`${current.pathname}${query ? `?${query}` : ""}`);
            };

            window.addEventListener("input", resetFestivalFilters, true);
            window.addEventListener("change", resetFestivalFilters, true);
            if (window.django?.jQuery) {
                window.django.jQuery([festival, template].filter(Boolean)).on("input change", resetFestivalFilters);
            }
        }
    }
    const table = document.getElementById("result_list");
    const scroller = table?.parentElement;
    const hint = document.querySelector("[data-table-scroll-hint]");
    if (scroller && hint) {
        const updateHint = () => {
            hint.hidden = scroller.scrollWidth <= scroller.clientWidth;
        };
        new ResizeObserver(updateHint).observe(scroller);
        updateHint();
    }
    const toolbar = document.getElementById("toolbar");
    const row = toolbar?.parentElement;
    if (row) row.classList.add("admin-list-toolbar");
});
