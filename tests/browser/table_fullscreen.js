// Open a published page with a multi-sheet table before running this check.
async page => {
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    const table = page.locator('[data-table]').first();
    const tabs = table.locator('[data-table-tab]');
    check(await tabs.count() >= 3, 'Need at least three sheets');
    const requests = [];
    page.on('request', request => {
        if (/^\/info\/files\/\d+\/sheets\/\d+\/$/.test(new URL(request.url()).pathname)) requests.push(request.url());
    });
    await tabs.nth(1).click();
    await table.locator('[data-table-sheet]').nth(1).locator('table').waitFor();
    const count = requests.length;
    const trigger = table.locator('[data-table-expand]');
    check(await trigger.getAttribute('aria-label') === 'Развернуть таблицу на весь экран', 'Icon button has no accessible label');
    const tableBounds = await table.boundingBox();
    const triggerBounds = await trigger.boundingBox();
    check(Math.abs(tableBounds.x + tableBounds.width - triggerBounds.x - triggerBounds.width) < 2, 'Icon is not at the right edge');
    await trigger.click();
    const dialog = page.locator('dialog.content-table-dialog[open]');
    await dialog.waitFor();
    check(await dialog.locator('[data-table-tab]:visible').count() === 0, 'Sheet tabs are visible in fullscreen');
    check(await dialog.locator('[data-table-sheet]').nth(1).isVisible(), 'Selected sheet was lost');
    check(await dialog.locator('[data-table-sheet]:visible').count() === 1, 'More than one sheet is visible');
    check(requests.length === count, 'Opening the dialog reloaded the selected sheet');
    check(await dialog.getByRole('button', {
        name: 'Закрыть'
    }).evaluate(el => el === document.activeElement), 'Close button did not receive focus');
    await dialog.getByRole('button', {
        name: 'Закрыть'
    }).click();
    await trigger.waitFor({
        state: 'visible'
    });
    check(await dialog.count() === 0 && await trigger.isVisible(), 'Close button did not restore the table');
    check(await tabs.nth(1).getAttribute('aria-pressed') === 'true', 'Selected sheet did not survive closing');
    check(await trigger.evaluate(el => el === document.activeElement), 'Focus did not return to the open button');
    const failedUrl = await table.locator('[data-table-sheet]').nth(2).getAttribute('data-table-url');
    await page.route(`**${failedUrl}`, route => route.abort());
    await tabs.nth(2).click();
    await trigger.click();
    check(await dialog.locator('[data-table-sheet]').nth(2).isVisible(), 'Newly selected sheet is not shown');
    const retry = dialog.getByRole('button', {
        name: 'Повторить'
    });
    await retry.waitFor();
    await page.unroute(`**${failedUrl}`);
    await retry.click();
    await dialog.locator('[data-table-sheet]').nth(2).locator('table').waitFor();
    await page.keyboard.press('Escape');
    await trigger.waitFor({
        state: 'visible'
    });
    check(await dialog.count() === 0 && await trigger.isVisible(), 'Escape did not close the dialog');
    await page.setViewportSize({
        width: 390,
        height: 844
    });
    await trigger.click();
    const bounds = await dialog.boundingBox();
    check(bounds && bounds.x === 0 && bounds.y === 0 && bounds.width === 390 && bounds.height === 844, 'Dialog did not fill mobile viewport');
    check(await dialog.getByRole('button', {
        name: 'Закрыть'
    }).isVisible(), 'Mobile close button is not visible');
    await page.screenshot({
        path: '.playwright-cli/table-fullscreen-mobile.png'
    });
    await dialog.getByRole('button', {
        name: 'Закрыть'
    }).click();
    return 'PASS: preserved sheet, close, focus, Escape and mobile viewport';
}
