document.addEventListener("alpine:init", () => {
    const unfoldTheme = window.theme;
    if (typeof unfoldTheme !== "function") return;
    const desktop = window.matchMedia("(width >= 800px)");
    let preference = null;
    try {
        preference = localStorage.getItem("sidebarOpen");
    } catch {
        /* Keep the preference in memory when storage is unavailable. */
    }
    const savedOpen = () => desktop.matches && preference !== "0";

    window.theme = (...args) => {
        const state = unfoldTheme(...args);
        // Use the 800px sidebar preference only while Unfold exposes both hooks.
        if (typeof state?.themeBindings?.["x-resize.window"] !== "function" ||
            typeof state.sidebarToggle !== "function") return state;
        let wasDesktop = desktop.matches;
        state.sidebarOpen = savedOpen;
        state.sidebarToggle = function() {
            this.sidebarOpen = !this.sidebarOpen;
            if (desktop.matches) {
                preference = this.sidebarOpen ? "1" : "0";
                try {
                    localStorage.setItem("sidebarOpen", preference);
                } catch {
                    /* The in-memory preference still applies on resize. */
                }
            }
        };
        state.themeBindings["x-resize.window"] = function() {
            if (wasDesktop !== desktop.matches) {
                wasDesktop = desktop.matches;
                this.sidebarOpen = savedOpen();
            }
        };
        return state;
    };
});
