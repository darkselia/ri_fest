// Run with: playwright-cli run-code --filename tests/browser/fee_error.js
async page => {
    await page.setContent(`
        <form data-application-form>
            <section data-date-fee-kopecks="50000" data-fee-field="1"></section>
            <section data-fee-field="2" data-fee-error></section>
            <div data-service-group="3"><input type="checkbox" data-kopecks="12000" value="1"></div>
            <output data-application-total data-fixed-kopecks="0">Недоступно</output>
        </form>
    `);
    await page.addScriptTag({
        path: 'static/shared/application_form.js'
    });
    const output = page.locator('[data-application-total]');
    if (await output.textContent() !== 'Недоступно') throw new Error('Invalid fee shows a total');
    await page.locator('input').check();
    if (await output.textContent() !== 'Недоступно') throw new Error('Selection exposed a partial total');
    await page.locator('[data-fee-error]').evaluate(e => {
        e.removeAttribute('data-fee-error');
        e.dataset.dateFeeKopecks = '30000';
    });
    await page.locator('form').dispatchEvent('fees-updated');
    if (await output.textContent() !== '920,00 ₽') throw new Error('Valid total is incorrect');
    return 'PASS: unavailable fee, service change and corrected total';
}
