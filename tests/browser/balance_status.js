// Run with: playwright-cli run-code --filename tests/browser/balance_status.js
async page => {
    await page.goto('http://localhost:8081/');
    await page.setContent(`
        <div data-payment-panel><span data-payment-amount>0,00</span>
            <span data-snapshot-paid></span><p data-snapshot-result><span></span><strong></strong></p>
            <form data-payment-form action="/payment-check/">
                <input type="hidden" name="payment_version" value="version">
                <input name="amount"><button type="submit" value="add">Прибавить</button>
                <div data-payment-status></div><button type="button" data-payment-refresh hidden>Обновить</button>
            </form>
        </div>
    `);
    await page.evaluate(() => {
        window.fetch = async () => new Response(JSON.stringify(window.nextBalance), {
            status: 200,
            headers: {
                'Content-Type': 'application/json'
            }
        });
    });
    await page.addScriptTag({
        path: 'static/admin/applications/admin_finance.js'
    });
    await page.addScriptTag({
        path: 'static/admin/applications/admin_payment.js'
    });
    for (const [state, label, amount] of [
            ['due', 'Переплата: другая подпись', '100,25 ₽'],
            ['overpaid', 'К доплате: другая подпись', '25,50 ₽'],
            ['settled', 'Другая подпись', '']
        ]) {
        await page.evaluate(([state, label, amount]) => {
            window.nextBalance = {
                amount_display: '75,00',
                paid_kopecks: '7500',
                payment_version: 'version',
                can_change_payment: true,
                errors: [],
                balance_state: state,
                balance_label: label,
                balance_amount_display: amount
            };
        }, [state, label, amount]);
        await page.locator('[name=amount]').fill('1');
        await page.locator('[data-payment-form] button[type=submit]').click();
        await page.waitForFunction(state => document.querySelector('[data-snapshot-result]').dataset.balanceState === state, state);
        if (await page.locator('[data-snapshot-result] span').textContent() !== label) throw new Error(`Label mismatch: ${state}`);
        if (await page.locator('[data-snapshot-result] strong').textContent() !== amount) throw new Error(`Amount mismatch: ${state}`);
    }
    return 'PASS: due, overpaid and settled remain independent of display labels';
}
