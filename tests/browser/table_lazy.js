// Open a published page with a multi-sheet table before running this check.
async page => {
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    const requests = [];
    page.on('request', request => {
        if (/^\/info\/files\/\d+\/sheets\/\d+\/$/.test(new URL(request.url()).pathname)) requests.push(request.url());
    });
    await page.reload();
    const table = page.locator('[data-table]').first();
    const tabs = table.locator('[data-table-tab]');
    const sheets = table.locator('[data-table-sheet]');
    check(await tabs.count() >= 3, 'Need at least three sheets');
    check(requests.length === 0, 'A hidden sheet loaded during initial page load');
    check(await sheets.nth(0).locator('table').count() === 1, 'First sheet was not rendered');
    check(await sheets.nth(1).locator('table').count() === 0, 'Second sheet was already rendered');
    await tabs.nth(1).click();
    await sheets.nth(1).locator('table').waitFor();
    check(requests.length === 1, 'Second sheet was not loaded once');
    await tabs.nth(0).click();
    await tabs.nth(1).click();
    check(requests.length === 1, 'Previously loaded sheet was loaded again');
    const failedUrl = await sheets.nth(2).getAttribute('data-table-url');
    await page.route(`**${failedUrl}`, route => route.abort());
    await tabs.nth(2).click();
    await sheets.nth(2).getByRole('status').getByText('Не удалось загрузить лист.', {
        exact: false
    }).waitFor();
    await page.unroute(`**${failedUrl}`);
    await page.waitForTimeout(50);
    await tabs.nth(2).click();
    await sheets.nth(2).locator('table').waitFor();
    check(await sheets.nth(1).isHidden(), 'Other sheets remained visible');
    return `PASS: ${await tabs.count()} sheets, lazy loading, reuse and retry`;
}
