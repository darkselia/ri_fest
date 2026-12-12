// Run with: playwright-cli run-code --filename tests/browser/payment_timeout.js
async page => {
    await page.goto('http://localhost:8081/');
    await page.setContent(`
        <div data-payment-panel>
            <span data-payment-amount>0,00</span>
            <form data-payment-form action="/payment-check/">
                <input type="hidden" name="payment_version" value="original-token">
                <input name="amount">
                <button type="submit" value="add">Прибавить</button>
                <div data-payment-status></div>
                <button type="button" data-payment-refresh hidden>Обновить оплату</button>
            </form>
        </div>
    `);
    let posts = 0;
    let refreshToken = '';
    await page.route('**/payment-check/**', async route => {
        const request = route.request();
        if (request.method() === 'GET') {
            refreshToken = request.headers()['x-payment-version'];
            await route.fulfill({
                json: {
                    amount_display: '0,00',
                    paid_kopecks: '0',
                    balance_display: 'Полностью оплачено',
                    payment_version: 'same-operation-token',
                    can_change_payment: true,
                    errors: []
                }
            });
        } else if (++posts === 1) {
            await route.abort('timedout');
        } else {
            if (!request.postData().includes('same-operation-token')) throw new Error('Operation token was lost');
            await route.fulfill({
                json: {
                    amount_display: '100,00',
                    paid_kopecks: '10000',
                    balance_display: 'Полностью оплачено',
                    payment_version: 'next-token',
                    can_change_payment: true,
                    errors: [],
                    message: 'Эта операция уже выполнена. Показана актуальная оплата.'
                }
            });
        }
    });
    await page.addScriptTag({
        path: 'static/admin/applications/admin_finance.js'
    });
    await page.addScriptTag({
        path: 'static/admin/applications/admin_payment.js'
    });
    const form = page.locator('[data-payment-form]');
    await form.locator('[name=amount]').fill('100');
    await form.locator('button[type=submit]').click();
    await form.locator('[data-payment-refresh]').waitFor({
        state: 'visible'
    });
    if (!await form.locator('button[type=submit]').isDisabled()) throw new Error('Payment remained enabled after timeout');
    await form.locator('[data-payment-refresh]').click();
    await form.locator('[data-payment-refresh]').waitFor({
        state: 'hidden'
    });
    if (refreshToken !== 'original-token') throw new Error('Refresh did not send the original operation token');
    await form.locator('button[type=submit]').click();
    await page.waitForFunction(() => document.querySelector('[data-payment-status]').textContent.includes('уже выполнена'));
    if (!(await page.locator('[data-payment-amount]').textContent()).includes('100')) throw new Error('Current payment not shown');
    return 'PASS: timeout, refresh token, repeat and updated payment';
}
