// Log in as a local test administrator before running. This test does not save a page.
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    const origin = new URL(page.url()).origin;
    await page.goto(`${origin}/admin/content/page/add/`);
    const source = page.locator('[data-page-copy-source]');
    const button = page.locator('[data-page-copy]');
    const url = await source.locator('option').nth(1).getAttribute('value');
    check(Boolean(url), 'Need a source page');
    await source.selectOption(url);
    await page.evaluate(url => {
        const original = window.fetch;
        window.copyRequests = [];
        window.copyAlerts = [];
        window.alert = message => window.copyAlerts.push(message);
        window.fetch = (target, options) => target === url ? new Promise((resolve, reject) => {
            window.copyRequests.push({
                resolve,
                reject
            });
        }) : original(target, options);
    }, url);
    await button.click();
    check(await button.isDisabled() && await source.isDisabled(), 'Copy controls not locked');
    await page.evaluate(() => document.querySelector('[data-page-copy]').dispatchEvent(new MouseEvent('click', {
        bubbles: true
    })));
    check(await page.evaluate(() => window.copyRequests.length) === 1, 'Double click started a second request');
    await page.locator('[data-block-add]').click();
    await page.locator('[data-block-editor] [data-field=title]').fill('Ручной блок');
    await page.evaluate(() => window.copyRequests[0].resolve({
        ok: true,
        json: async () => ({
            blocks: [{
                kind: 'text',
                title: 'Копия',
                text: '',
                visible: true
            }]
        })
    }));
    await button.waitFor({
        state: 'visible'
    });
    await page.waitForFunction(() => !document.querySelector('[data-page-copy]').disabled);
    let blocks = await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value));
    check(blocks.length === 2 && blocks[0].title === 'Ручной блок' && blocks[1].title === 'Копия', 'Copy duplicated or overwrote editor changes');
    check(await source.isEnabled(), 'Source remained locked after success');
    await button.click();
    await page.evaluate(() => window.copyRequests[1].reject(new Error('Network error')));
    await page.waitForFunction(() => !document.querySelector('[data-page-copy]').disabled);
    check(await source.isEnabled() && await page.evaluate(() => window.copyAlerts.length === 1), 'Failure did not unlock controls or report error');
    blocks = await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value));
    check(blocks.length === 2, 'Failed copy changed blocks');
    await button.click();
    await page.evaluate(() => window.copyRequests[2].resolve({
        ok: true,
        json: async () => ({
            blocks: [{
                kind: 'text',
                title: 'Повтор',
                text: '',
                visible: true
            }]
        })
    }));
    await page.waitForFunction(() => !document.querySelector('[data-page-copy]').disabled);
    blocks = await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value));
    check(blocks.length === 3 && blocks[2].title === 'Повтор', 'Intentional repeat did not work');

    await page.reload();
    await source.selectOption(url);
    const responsePromise = page.waitForResponse(response => response.url().endsWith(url));
    await button.click();
    const response = await responsePromise;
    const actual = await response.json();
    await page.waitForFunction(() => !document.querySelector('[data-page-copy]').disabled);
    blocks = await page.evaluate(() => JSON.parse(document.querySelector('[name=blocks]').value));
    check(response.ok() && blocks.length === actual.blocks.length, 'Real server copy failed');
    return 'PASS: double click, editing while pending, error, retry and real server copy';
}
