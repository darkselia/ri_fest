// Log in to a local test account with page and file permissions before running.
// This test does not submit forms or upload files to the server.
// Run with: playwright-cli run-code --filename tests/browser/content_uploads.js
async page => {
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    const origin = new URL(page.url()).origin;
    const file = {
        name: 'example.png',
        mimeType: 'image/png',
        buffer: Buffer.from('synthetic')
    };
    const installFake = async () => page.evaluate(() => {
        window.__uploadJobs = [];
        window.uploadContentFile = (url, file, kind, csrf, signal) => new Promise((resolve, reject) => {
            window.__uploadJobs.push({
                resolve,
                reject,
                signal,
                kind
            });
        });
        window.alert = message => {
            window.__lastAlert = message;
        };
    });
    const resolve = async (index, id) => page.evaluate(({
        index,
        id
    }) => {
        window.__uploadJobs[index].resolve({
            id,
            name: `example-${id}.png`
        });
    }, {
        index,
        id
    });
    const pendingBlocked = async selector => page.evaluate(selector => {
        window.__lastAlert = '';
        document.querySelector(selector).dispatchEvent(new Event('submit', {
            bubbles: true,
            cancelable: true
        }));
        return window.__lastAlert.includes('загрузки');
    }, selector);

    await page.goto(`${origin}/admin/content/page/add/`);
    const transport = await page.evaluate(async () => {
        const originalFetch = window.fetch;
        const originalSetTimeout = window.setTimeout;
        window.fetch = (_, options) => new Promise((resolve, reject) => {
            options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        });
        window.setTimeout = (fn, delay, ...args) => originalSetTimeout(fn, delay === 120000 ? 20 : delay, ...args);
        try {
            const file = new File(['x'], 'example.png', {
                type: 'image/png'
            });
            const timedOut = await window.uploadContentFile('/upload/', file, 'image', 'csrf').catch(error => error.message);
            const controller = new AbortController();
            const request = window.uploadContentFile('/upload/', file, 'image', 'csrf', controller.signal).catch(error => error.message);
            controller.abort();
            const cancelled = await request;
            return {
                timedOut,
                cancelled
            };
        } finally {
            window.fetch = originalFetch;
            window.setTimeout = originalSetTimeout;
        }
    });
    check(transport.timedOut.includes('слишком много времени') && transport.timedOut.includes('мог сохраниться'), 'Timeout did not release the request');
    check(transport.cancelled.includes('отменена') && transport.cancelled.includes('мог сохраниться'), 'Cancellation did not release the request');
    await page.locator('[data-block-add]').click();
    await page.locator('[data-block-editor] [data-field=kind]').selectOption('image');
    await page.evaluate(() => {
        window.__originalFetch = window.fetch;
        window.__originalSetTimeout = window.setTimeout;
        window.fetch = (url, options) => String(url).includes('upload-inline') ? new Promise((resolve, reject) => {
            options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        }) : window.__originalFetch(url, options);
        window.setTimeout = (fn, delay, ...args) => window.__originalSetTimeout(fn, delay === 120000 ? 20 : delay, ...args);
        window.alert = message => {
            window.__lastAlert = message;
        };
    });
    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await page.locator('[data-page-upload-notice]').getByText('слишком много времени').waitFor();
    check(!await pendingBlocked('#page_form'), 'Timed-out upload kept page locked');
    await page.evaluate(() => {
        window.fetch = window.__originalFetch;
        window.setTimeout = window.__originalSetTimeout;
    });
    await installFake();
    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    check(await pendingBlocked('#page_form'), 'Page saved during upload');
    await page.locator('[data-block-editor] [data-field=kind]').selectOption('table');
    check(await page.evaluate(() => window.__uploadJobs[0].signal.aborted), 'Type change did not cancel upload');
    await resolve(0, 501);
    check(await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value)[0].kind === 'table' && !JSON.parse(document.querySelector('[name=blocks]').value)[0].file_id), 'Late upload changed the block type or file');
    check(!await pendingBlocked('#page_form'), 'Canceled upload kept page locked');

    await page.locator('[data-block-editor] [data-field=kind]').selectOption('image');
    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await page.locator('[data-block-editor] [data-upload-status]').getByText('Загружаем файл').waitFor();
    await page.getByRole('button', {
        name: 'Отменить загрузку'
    }).click();
    await resolve(1, 502);
    check(await page.evaluate(() => window.__uploadJobs[1].signal.aborted && !JSON.parse(document.querySelector('[name=blocks]').value)[0].file_id), 'Manual cancellation applied a late file');
    check(!await pendingBlocked('#page_form'), 'Manual cancellation kept page locked');

    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await page.evaluate(() => {
        const select = document.querySelector('[data-block-editor] select.unfold-admin-autocomplete');
        select.add(new Option('Другой файл', '123456'));
        window.django.jQuery(select).val('123456').trigger('change');
    });
    await resolve(2, 503);
    check(await page.evaluate(() => window.__uploadJobs[2].signal.aborted && JSON.parse(document.querySelector('[name=blocks]').value)[0].file_id === '123456'), 'New selection was overwritten');

    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await page.getByRole('button', {
        name: 'Удалить блок'
    }).click();
    await resolve(3, 504);
    check(await page.evaluate(() => window.__uploadJobs[3].signal.aborted && JSON.parse(document.querySelector('[name=blocks]').value).length === 0), 'Deleted block received a file');
    check(!await pendingBlocked('#page_form'), 'Deleted block kept page locked');

    await page.locator('[data-block-add]').click();
    await page.locator('[data-block-editor] [data-field=kind]').selectOption('image');
    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await page.evaluate(() => window.__uploadJobs[4].reject(new Error('Ошибка сети')));
    check(await page.locator('[data-page-upload-notice]').textContent() === 'Ошибка сети', 'Upload error not shown');
    check(!await pendingBlocked('#page_form'), 'Failed upload kept page locked');
    await page.locator('[data-block-editor] [data-upload]').setInputFiles(file);
    await resolve(5, 505);
    check(await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value)[0].file_id === '505'), 'Successful upload was not selected');

    await page.goto(`${origin}/admin/content/sitesettings/1/change/`);
    await installFake();
    const images = page.locator('[data-site-image-select]');
    check(await images.count() >= 2, 'Expected two image settings');
    const first = images.nth(0);
    const second = images.nth(1);
    await first.locator('[data-site-image-file]').setInputFiles(file);
    await second.locator('[data-site-image-file]').setInputFiles(file);
    check(await pendingBlocked('#sitesettings_form'), 'Site settings saved during upload');
    await first.locator('xpath=../*[@data-site-image-cancel]').click();
    await resolve(0, 601);
    check(await page.evaluate(() => window.__uploadJobs[0].signal.aborted), 'Settings cancellation did not abort');
    check(await pendingBlocked('#sitesettings_form'), 'Another upload did not keep settings locked');
    await second.locator('select').evaluate(select => {
        select.add(new Option('Другой файл', '123457'));
        window.django.jQuery(select).val('123457').trigger('change');
    });
    await resolve(1, 602);
    check(await second.locator('select').inputValue() === '123457', 'Settings selection overwritten by late response');
    check(!await pendingBlocked('#sitesettings_form'), 'Settings remained locked after cancellations');
    await first.locator('[data-site-image-file]').setInputFiles(file);
    await page.evaluate(() => window.__uploadJobs[2].reject(new Error('Ошибка сети')));
    check((await first.locator('xpath=following-sibling::*[1]').textContent()).includes('Ошибка сети'), 'Settings error not shown');
    check(!await pendingBlocked('#sitesettings_form'), 'Settings remained locked after failure');
    check(!errors.length, `Unexpected browser error: ${errors.join('; ')}`);
    return 'PASS: upload timeout, cancellation, stale responses, save blocking, errors and two editors';
}
