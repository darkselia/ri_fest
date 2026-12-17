// Run with: playwright-cli run-code --filename tests/browser/preview_theme.js
async page => {
    await page.goto('about:blank');
    await page.setContent(`
        <dialog open>
            <select data-preview-theme><option value="light">Светлая</option><option value="dark">Тёмная</option></select>
            <iframe sandbox="allow-same-origin"></iframe>
        </dialog>
    `);
    await page.addScriptTag({
        path: 'static/admin/editors/schema_controls.js'
    });
    await page.evaluate(() => window.schemaControls.previewTheme(document.querySelector('dialog')));
    const frame = page.locator('iframe');
    const dark = () => frame.evaluate(el => el.contentDocument.documentElement.classList.contains('dark'));
    await page.locator('select').selectOption('dark');
    if (!await dark()) throw new Error('Dark theme was not applied');
    await frame.evaluate(el => el.srcdoc = '<html><body>Preview</body></html>');
    await page.waitForFunction(() => document.querySelector('iframe').contentDocument?.body?.textContent === 'Preview');
    if (!await dark()) throw new Error('Theme was lost on preview reload');
    await page.locator('select').selectOption('light');
    if (await dark()) throw new Error('Light theme was not applied');
    if (await frame.getAttribute('sandbox') !== 'allow-same-origin') throw new Error('Sandbox changed');
    return 'PASS: theme switching, reload and sandbox';
}
