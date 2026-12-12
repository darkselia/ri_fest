// Log in as a test administrator and open a disposable festival before running.
// The test intercepts preview requests and does not save changes.
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    const festivalUrl = page.url();
    const origin = new URL(festivalUrl).origin;
    const install = async endpoint => page.evaluate(endpoint => {
        const original = window.fetch;
        window.jobs = [];
        window.alerts = [];
        window.alert = message => window.alerts.push(message);
        window.fetch = (url, options) => String(url).includes(endpoint) ? new Promise((resolve, reject) => {
            window.jobs.push({
                resolve,
                reject
            });
        }) : original(url, options);
    }, endpoint);
    const finish = async (index, html, ok = true) => page.evaluate(({
        index,
        html,
        ok
    }) => {
        window.jobs[index].resolve({
            ok,
            redirected: false,
            text: async () => html,
            json: async () => ({
                html,
                error: html
            })
        });
    }, {
        index,
        html,
        ok
    });
    const fail = async index => page.evaluate(index => window.jobs[index].reject(new Error('Старая ошибка')), index);
    await page.goto(`${origin}/admin/content/page/add/`);
    const previewUrl = await page.locator('[data-page-preview-url]').getAttribute('data-page-preview-url');
    await install(previewUrl);
    const pageButton = page.locator('[data-page-preview]');
    const pageDialog = page.locator('#page-preview');
    await pageButton.click();
    await pageButton.click();
    await finish(1, '<p>NEW PAGE</p>');
    await pageDialog.waitFor({
        state: 'visible'
    });
    await finish(0, '<p>OLD PAGE</p>');
    check((await pageDialog.locator('iframe').getAttribute('srcdoc')).includes('NEW PAGE'), 'Old page replaced new page');
    await page.evaluate(() => document.querySelector('[data-page-preview]').click());
    await pageDialog.locator('[data-preview-close]').click();
    await finish(2, '<p>AFTER CLOSE</p>');
    check(!await pageDialog.evaluate(el => el.open), 'Closed page preview reopened');
    await pageButton.click();
    await pageButton.click();
    await finish(4, '<p>NEW PAGE 2</p>');
    await fail(3);
    check((await pageDialog.locator('iframe').getAttribute('srcdoc')).includes('NEW PAGE 2'), 'Old page error changed preview');
    check(await page.evaluate(() => window.alerts.length === 0), 'Old page error displayed an alert');
    await page.evaluate(() => {
        document.querySelector('#page-preview [data-preview-close]').click();
        document.querySelector('[data-page-preview]').click();
    });
    await finish(5, '<p>REOPEN PAGE</p>');
    await pageDialog.waitFor({
        state: 'visible'
    });
    check((await pageDialog.locator('iframe').getAttribute('srcdoc')).includes('REOPEN PAGE'), 'Immediate reopening lost the new request');

    await page.goto(festivalUrl);
    const root = page.locator('#schema-editor');
    if (!await root.evaluate(el => el.open)) await root.locator('summary').first().click();
    const schemaUrl = await root.getAttribute('data-preview-url');
    check(Boolean(schemaUrl), 'Schema preview URL missing');
    await install(schemaUrl);
    const schemaButton = root.locator('[data-show-preview]');
    const schemaDialog = page.locator('#schema-preview-dialog');
    await schemaButton.click();
    await page.evaluate(() => document.querySelector('[data-show-preview]').click());
    await finish(1, '<p>NEW SCHEMA</p>');
    await fail(0);
    check((await schemaDialog.locator('iframe').getAttribute('srcdoc')).includes('NEW SCHEMA'), 'Old schema error changed preview');
    check(!await root.locator('[data-notice=preview]').isVisible(), 'Old schema error displayed a message');
    await page.evaluate(() => document.querySelector('[data-show-preview]').click());
    await schemaDialog.locator('[data-preview-close]').click();
    await finish(2, '<p>AFTER CLOSE</p>');
    check(!await schemaDialog.evaluate(el => el.open), 'Closed schema preview reopened');
    check(!(await schemaDialog.locator('iframe').getAttribute('srcdoc')).includes('AFTER CLOSE'), 'Closed schema preview was updated');
    await schemaButton.click();
    await finish(3, 'Актуальная ошибка', false);
    check((await root.locator('[data-notice=preview]').textContent()).includes('Актуальная ошибка'), 'Current error was suppressed');
    await page.evaluate(() => document.querySelector('[data-show-preview]').click());
    await page.evaluate(() => document.querySelector('[data-show-preview]').click());
    await finish(5, '<p>NEW SCHEMA 2</p>');
    await finish(4, '<p>OLD SCHEMA</p>');
    check((await schemaDialog.locator('iframe').getAttribute('srcdoc')).includes('NEW SCHEMA 2'), 'Old schema response replaced new preview');
    check(!await root.locator('[data-notice=preview]').isVisible(), 'Successful schema preview retained an error');
    return 'PASS: latest preview wins; stale success, error and close are ignored';
}
