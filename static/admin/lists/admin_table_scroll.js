document.addEventListener("DOMContentLoaded", () => {
    const rail = document.querySelector(".admin-table-rail");
    const table = document.querySelector("#result_list, .answer-table__scroll table");
    if (!table) return;
    const scroller = table.parentElement;
    const scrollKey = "ri-fest:table-sort-scroll";
    table.tHead?.addEventListener("click", event => {
        const link = event.target.closest("a[href]");
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        try {
            sessionStorage.setItem(scrollKey, JSON.stringify({
                destination: link.href,
                top: window.scrollY,
                left: scroller.scrollLeft
            }));
        } catch {
            // Sorting still works if storage is unavailable.
        }
    });
    try {
        const savedScroll = JSON.parse(sessionStorage.getItem(scrollKey));
        sessionStorage.removeItem(scrollKey);
        if (savedScroll?.destination === location.href) {
            const restore = () => requestAnimationFrame(() => {
                window.scrollTo(0, savedScroll.top);
                scroller.scrollLeft = savedScroll.left;
            });
            if (document.fonts) document.fonts.ready.then(restore);
            else restore();
        }
    } catch {
        // Storage can be disabled.
    }
    if (!rail) return;
    if (table.id === "result_list" && document.body.matches(".app-applications.model-application")) {
        const headers = table.querySelectorAll("thead th");
        let extraWidth = 0;
        ["total_display", "paid_display", "balance_display"].forEach(field => {
            const cells = [...table.querySelectorAll(`.field-${field}`)];
            if (!cells.length) return;
            const header = headers[cells[0].cellIndex];
            const needed = Math.max(...cells.map(cell => cell.scrollWidth));
            if (header && needed > header.clientWidth) {
                extraWidth += needed - header.clientWidth;
                header.style.width = `${needed}px`;
            }
        });
        if (extraWidth) table.style.minWidth = `${table.offsetWidth + extraWidth}px`;
    }
    const slider = rail.querySelector("input");
    if (!slider) return;
    const update = () => {
        const footer = rail.parentElement;
        const padding = parseFloat(getComputedStyle(footer).paddingLeft) || 0;
        rail.style.width = `${scroller.clientWidth}px`;
        rail.style.marginLeft = `${scroller.getBoundingClientRect().left - footer.getBoundingClientRect().left - padding}px`;
        slider.max = Math.max(0, scroller.scrollWidth - scroller.clientWidth);
        rail.hidden = slider.max === "0";
        slider.value = scroller.scrollLeft;
    };
    scroller.addEventListener("scroll", () => {
        slider.value = scroller.scrollLeft;
    });
    slider.addEventListener("input", () => {
        scroller.scrollLeft = Number(slider.value);
    });
    const safeUpdate = () => {
        try {
            update();
            scroller.classList.toggle(
                "admin-table-scroll-ready",
                !rail.hidden && getComputedStyle(rail).display !== "none"
            );
        } catch (error) {
            scroller.classList.remove("admin-table-scroll-ready");
            rail.hidden = true;
            console.error("Не удалось настроить прокрутку таблицы", error);
        }
    };
    try {
        const observer = new ResizeObserver(safeUpdate);
        observer.observe(scroller);
        observer.observe(table);
        observer.observe(rail.parentElement);
        window.addEventListener("resize", safeUpdate);
        // Sidebar transitions can change the table's position without resizing it.
        document.addEventListener("transitionend", event => {
            if (event.target.contains(scroller)) safeUpdate();
        });
        safeUpdate();
    } catch (error) {
        rail.hidden = true;
        console.error("Не удалось настроить прокрутку таблицы", error);
    }
});
