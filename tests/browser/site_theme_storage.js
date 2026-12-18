// Run with: playwright-cli run-code --filename tests/browser/site_theme_storage.js
async page => {
    const browser = page.context().browser();
    const html = '<html><head><script src="/static/site/theme.js"></script></head><body><select data-site-theme disabled><option value="light">Светлая</option><option value="dark">Тёмная</option></select><p data-site-theme-help role="status" hidden></p></body></html>';
    for (const blocked of ['read', 'write']) {
        const context = await browser.newContext();
        try {
            await context.addInitScript(blocked => {
                const method = blocked === 'read' ? 'getItem' : 'setItem';
                Storage.prototype[method] = () => {
                    throw new DOMException('Blocked', 'SecurityError');
                };
            }, blocked);
            await context.route('**/theme-storage-test/', route => route.fulfill({
                contentType: 'text/html; charset=utf-8',
                body: html
            }));
            const tab = await context.newPage();
            await tab.goto('http://localhost:8081/theme-storage-test/');
            const select = tab.locator('[data-site-theme]');
            const help = tab.locator('[data-site-theme-help]');
            if (await select.isDisabled() || !await help.isVisible()) throw new Error('Theme control is not ready');
            if (blocked === 'read' && !await help.textContent().then(text => text.includes('не сохраниться'))) throw new Error('Missing read warning');
            await select.selectOption('dark');
            if (!await tab.locator('html.dark').count()) throw new Error('Theme was not applied');
            const text = await help.textContent();
            if (blocked === 'write' && !text.includes('не сохранил')) throw new Error('Missing write warning');
            if (blocked === 'read' && !text.includes('не сохраниться')) throw new Error('Read warning was lost');
        } finally {
            await context.close();
        }
    }
}
