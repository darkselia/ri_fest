// Run with: playwright-cli run-code --filename tests/browser/financial_consistency.js
async page => {
    await page.goto('about:blank');
    await page.setContent(`
        <form data-application-form>
            <div data-date-fee-kopecks="20005" data-fee-field="1"></div>
            <fieldset data-service-group="2">
                <input id="service" type="checkbox" data-kopecks="1997" value="1" checked>
                <input id="refusal" type="checkbox" data-kopecks="0" data-opt-out="true" value="2">
            </fieldset>
            <div data-balance data-paid-kopecks="30000" data-balance-due-label="К доплате" data-balance-overpaid-label="Переплата" data-balance-settled-label="Полностью оплачено">
                <output data-application-total data-fixed-kopecks="500"></output>
                <span data-balance-paid></span>
                <div data-balance-result><span></span><strong></strong></div>
            </div>
        </form>
    `);
    await page.addScriptTag({
        path: 'static/shared/application_form.js'
    });
    const assertState = async (total, state, amount) => {
        const text = selector => page.locator(selector).textContent();
        if (!(await text('[data-application-total]')).replace(/\s/g, '').includes(total)) throw Error('total');
        if (await page.locator('[data-balance-result]').getAttribute('data-balance-state') !== state) throw Error('balance state');
        if (!(await text('[data-balance-result] strong')).replace(/\s/g, '').includes(amount)) throw Error('balance amount');
    };
    await assertState('225,02', 'overpaid', '74,98');
    await page.locator('#refusal').check();
    await assertState('205,05', 'overpaid', '94,95');
    await page.locator('[data-balance]').evaluate(el => {
        el.dataset.paidKopecks = '20505';
    });
    await page.locator('form').dispatchEvent('fees-updated');
    await assertState('205,05', 'settled', '');
    await page.locator('[data-balance]').evaluate(el => {
        el.dataset.paidKopecks = '10000';
        el.dataset.balanceDueLabel = 'Другая подпись долга';
    });
    await page.locator('form').dispatchEvent('fees-updated');
    await assertState('205,05', 'due', '105,05');
    if (await page.locator('[data-balance-result] span').textContent() !== 'Другая подпись долга') throw Error('Label did not come from the server');
    return 'PASS: service, refusal, fixed hidden amount, fee and three balance states';
}
