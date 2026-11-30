document.querySelectorAll("[data-table]").forEach(table => {
    const tabs = table.querySelector("[data-table-tabs]");
    if (!tabs) return;
    const buttons = [...tabs.querySelectorAll("[data-table-tab]")];
    const sheets = [...table.querySelectorAll("[data-table-sheet]")];
    const select = index => {
        buttons.forEach((button, i) => button.setAttribute("aria-pressed", String(i === index)));
        sheets.forEach((sheet, i) => {
            sheet.hidden = i !== index;
        });
    };
    buttons.forEach((button, index) => button.addEventListener("click", () => select(index)));
    select(0);
    tabs.hidden = false;
});
