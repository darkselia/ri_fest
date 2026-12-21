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
                <button type="button" data-payment-retry hidden>Повторить операцию</button>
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
                    payment_version: 'original-token',
                    operation_status: 'pending',
                    can_change_payment: true,
                    errors: []
                }
            });
        } else if (++posts === 1) {
            await route.abort('timedout');
        } else if (posts === 2) {
            await route.fulfill({
                status: 409,
                json: {
                    amount_display: '0,00',
                    paid_kopecks: '0',
                    payment_version: 'unsafe-new-token',
                    can_change_payment: true,
                    errors: ['Подтверждение устарело.']
                }
            });
        } else {
            const body = request.postData();
            if (!body.includes('original-token') || !body.includes('100') || !body.includes('add')) {
                throw new Error('Retry changed the original operation');
            }
            await route.fulfill({
                json: {
                    amount_display: '100,00',
                    paid_kopecks: '10000',
                    payment_version: 'next-token',
                    can_change_payment: true,
                    errors: [],
                    message: 'Прибавлено 100,00 ₽.'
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
    await page.waitForFunction(() => document.querySelector('[data-payment-status]').textContent.includes('пока неизвестен'));
    if (refreshToken !== 'original-token') throw new Error('Refresh did not send the original token');
    if (!await form.locator('button[type=submit]').isDisabled()) throw new Error('Pending operation allowed a new payment');
    await form.locator('[data-payment-retry]').click();
    await page.waitForFunction(() => document.querySelector('[data-payment-status]').textContent.includes('всё ещё неизвестен'));
    if (!await form.locator('button[type=submit]').isDisabled()) throw new Error('Rejected retry allowed a new payment');
    if (await form.locator('[name=payment_version]').inputValue() !== 'original-token') throw new Error('Rejected retry replaced the original token');
    await form.locator('[data-payment-retry]').click();
    await page.waitForFunction(() => document.querySelector('[data-payment-status]').textContent.includes('Прибавлено 100,00'));
    if (await form.locator('[name=amount]').inputValue() !== '') throw new Error('Completed amount was not cleared');
    if (!(await page.locator('[data-payment-amount]').textContent()).includes('100')) throw new Error('Current payment not shown');
    return 'PASS: timeout, pending status, rejected retry, safe retry and confirmed payment';
}
