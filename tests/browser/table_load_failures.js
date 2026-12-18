// Run with: playwright-cli run-code --filename tests/browser/table_load_failures.js
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    await page.goto('about:blank');
    await page.setContent(`
        <div data-table>
            <button type="button" data-table-expand hidden>Развернуть</button>
            <div data-table-tabs hidden>
                <button type="button" data-table-tab>Первый</button>
                <button type="button" data-table-tab>Второй</button>
                <button type="button" data-table-tab>Третий</button>
            </div>
            <div data-table-sheet><div data-table-content>Первый</div></div>
            <div data-table-sheet data-table-url="/second" hidden><div data-table-content></div></div>
            <div data-table-sheet data-table-url="/third" hidden><div data-table-content></div></div>
        </div>
    `);
    await page.evaluate(() => {
        const originalTimeout = window.setTimeout;
        window.setTimeout = (fn, delay, ...args) => originalTimeout(fn, delay === 30000 ? 150 : delay, ...args);
        window.mode = 'hang';
        window.calls = [];
        window.fetch = (url, options) => {
            window.calls.push(url);
            if (window.mode === 'hang') return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
                once: true
            }));
            if (window.mode === 'bodyhang') return Promise.resolve({
                ok: true,
                status: 200,
                redirected: false,
                text: () => new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
                    once: true
                }))
            });
            if (window.mode === 'network') return Promise.reject(new TypeError('Network error'));
            if (window.mode === 'redirect') return Promise.resolve({
                ok: true,
                status: 200,
                redirected: true,
                text: async () => '<p>Страница входа</p>'
            });
            if (['401', '403', '404', '500'].includes(window.mode)) return Promise.resolve({
                ok: false,
                status: Number(window.mode),
                redirected: false
            });
            return Promise.resolve({
                ok: true,
                status: 200,
                redirected: false,
                text: async () => '<table><tr><td>Лист загружен</td></tr></table>'
            });
        };
    });
    await page.addScriptTag({
        path: 'static/site/content_tables.js'
    });
    const tabs = page.locator('[data-table-tab]');
    const sheets = page.locator('[data-table-sheet]');
    await tabs.nth(1).click();
    await tabs.nth(0).click();
    await tabs.nth(1).click();
    check(await page.evaluate(() => window.calls.length) === 1, 'Duplicate request while pending');
    await tabs.nth(0).click();
    await page.waitForFunction(() => document.querySelectorAll('[data-table-content]')[1].textContent.includes('слишком много времени'));
    check(await sheets.nth(0).isVisible() && await sheets.nth(1).isHidden(), 'Timeout changed selected sheet');
    await page.evaluate(() => window.mode = 'bodyhang');
    await tabs.nth(1).click();
    await sheets.nth(1).getByText('Загрузка листа заняла слишком много времени.', {
        exact: false
    }).waitFor();
    await page.evaluate(() => window.mode = 'ok');
    await sheets.nth(1).getByRole('button', {
        name: 'Повторить'
    }).click();
    await sheets.nth(1).locator('table').waitFor();
    for (const mode of ['401', '403', '404', 'redirect', 'network', '500']) {
        await page.evaluate(mode => window.mode = mode, mode);
        await tabs.nth(2).click();
        const content = sheets.nth(2).locator('[data-table-content]');
        if (mode === 'network' || mode === '500') {
            await content.getByRole('button', {
                name: 'Повторить'
            }).waitFor();
        } else {
            await content.getByRole('button', {
                name: 'Обновить страницу'
            }).waitFor();
            check(!(await content.textContent()).includes('Страница входа'), 'Redirect content exposed as a sheet');
        }
        await tabs.nth(0).click();
    }
    await page.evaluate(() => window.mode = 'hang');
    await tabs.nth(2).click();
    await page.locator('[data-table-expand]').click();
    const dialog = page.locator('dialog.content-table-dialog[open]');
    check(await dialog.locator('[data-table-sheet]').nth(2).isVisible(), 'Fullscreen lost selected sheet');
    await dialog.getByRole('button', {
        name: 'Закрыть'
    }).click();
    check(await tabs.nth(2).getAttribute('aria-pressed') === 'true', 'Selection changed after fullscreen');
    await sheets.nth(2).getByRole('button', {
        name: 'Повторить'
    }).waitFor();
    await page.evaluate(() => window.mode = 'ok');
    await sheets.nth(2).getByRole('button', {
        name: 'Повторить'
    }).click();
    await sheets.nth(2).locator('table').waitFor();
    await page.evaluate(() => {
        window.mode = '404';
        const frame = document.createElement('iframe');
        frame.setAttribute('sandbox', 'allow-same-origin');
        frame.setAttribute('data-preview-frame', '');
        frame.srcdoc = '<div data-table><div data-table-tabs><button type="button" data-table-tab>Первый</button><button type="button" data-table-tab>Второй</button></div><div data-table-sheet><div data-table-content></div></div><div data-table-sheet data-table-url="/missing"><div data-table-content></div></div></div>';
        document.body.append(frame);
    });
    await page.frameLocator('iframe').locator('[data-table]').waitFor();
    await page.evaluate(() => window.initContentTables(document.querySelector('iframe').contentDocument));
    const frame = page.frameLocator('iframe');
    await frame.locator('[data-table-tab]').nth(1).click();
    const notice = frame.locator('[data-table-sheet]').nth(1);
    await notice.getByText('Закройте и снова откройте предпросмотр', {
        exact: false
    }).waitFor();
    check(await notice.getByRole('button', {
        name: 'Обновить страницу'
    }).count() === 0, 'Preview offered a misleading page reload');
    return 'PASS: timeout, access errors, redirect, retry, switching and fullscreen';
}
