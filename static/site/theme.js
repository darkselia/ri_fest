(() => {
    const key = 'ri-fest-site-theme';
    let theme = 'light';
    let storageReadable = true;
    try {
        theme = localStorage.getItem(key) === 'dark' ? 'dark' : 'light';
    } catch (_) {
        storageReadable = false;
    }
    const apply = (value) => document.documentElement.classList.toggle('dark', value === 'dark');
    apply(theme);
    document.addEventListener('DOMContentLoaded', () => {
        const select = document.querySelector('[data-site-theme]');
        if (!select) return;
        const help = document.querySelector('[data-site-theme-help]');
        const savedText = 'Выбор сохраняется в этом браузере.';
        const unreadableText = 'Не удалось прочитать сохранённую тему. Выбранная тема может не сохраниться.';
        const showHelp = (text) => {
            if (!help) return;
            help.textContent = text;
            help.hidden = false;
        };
        select.disabled = false;
        select.value = theme;
        showHelp(storageReadable ? savedText : unreadableText);
        select.addEventListener('change', () => {
            theme = select.value;
            apply(theme);
            try {
                localStorage.setItem(key, theme);
                showHelp(storageReadable ? savedText : unreadableText);
            } catch (_) {
                showHelp('Браузер не сохранил тему. Она действует только на этой странице.');
            }
        });
    });
})();
