(() => {
    const key = 'ri-fest-site-theme';
    let theme = 'light';
    try {
        theme = localStorage.getItem(key) === 'dark' ? 'dark' : 'light';
    } catch (_) {
        // Сайт остаётся доступным, когда хранилище браузера отключено.
    }
    const apply = (value) => document.documentElement.classList.toggle('dark', value === 'dark');
    apply(theme);
    document.addEventListener('DOMContentLoaded', () => {
        const select = document.querySelector('[data-site-theme]');
        if (!select) return;
        select.value = theme;
        select.addEventListener('change', () => {
            theme = select.value;
            apply(theme);
            try {
                localStorage.setItem(key, theme);
            } catch (_) {
                // Тема действует до закрытия страницы без постоянного хранилища.
            }
        });
    });
})();
