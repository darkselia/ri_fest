// Run with: playwright-cli run-code --filename tests/browser/site_theme.js
async page => {
    await page.goto('http://localhost:8081/');
    await page.evaluate(() => localStorage.removeItem('ri-fest-site-theme'));
    await page.route('**/theme-review-test/', route => route.fulfill({
        contentType: 'text/html',
        body: '<html><head><script src="/static/site/theme.js"></script></head><body><label>Тема<select data-site-theme><option value="light">Светлая</option><option value="dark">Тёмная</option></select></label></body></html>'
    }));
    try {
        await page.goto('http://localhost:8081/theme-review-test/');
        const select = page.locator('[data-site-theme]');
        if (await select.inputValue() !== 'light') throw new Error('Expected default light theme');
        await select.selectOption('dark');
        await page.reload();
        if (await select.inputValue() !== 'dark' || !await page.locator('html.dark').count()) throw new Error('Dark theme was not restored');
        await select.selectOption('light');
        await page.reload();
        if (await select.inputValue() !== 'light' || await page.locator('html.dark').count()) throw new Error('Light theme was not restored');
    } finally {
        await page.evaluate(() => localStorage.removeItem('ri-fest-site-theme'));
        await page.unroute('**/theme-review-test/');
    }
}
