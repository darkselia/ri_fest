// Run with: playwright-cli run-code --filename tests/browser/application_refusal.js
async page => {
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    for (const hasTotal of [true, false]) {
        await page.goto('about:blank');
        await page.setContent(`
            <form data-application-form>
                <fieldset data-service-group="1">
                    <input id="locked" type="checkbox" data-kopecks="100" value="locked" disabled>
                    <input id="normal" type="checkbox" data-kopecks="200" value="normal" checked>
                    <input id="refusal" type="checkbox" data-kopecks="0" data-opt-out="true" value="refusal">
                </fieldset>
                <fieldset data-service-group="2">
                    <input id="other" type="checkbox" data-kopecks="300" value="other" checked>
                    <input id="other-refusal" type="checkbox" data-kopecks="0" data-opt-out="true" value="other-refusal">
                </fieldset>
                <fieldset data-service-group="3">
                    <input id="readonly" type="checkbox" data-kopecks="400" value="readonly" disabled>
                    <input id="readonly-refusal" type="checkbox" data-kopecks="0" data-opt-out="true" value="readonly-refusal" disabled checked>
                </fieldset>
                <fieldset data-service-group="4">
                    <input id="radio" type="radio" data-kopecks="500" value="radio" checked>
                    <input id="radio-refusal" type="radio" data-kopecks="0" data-opt-out="true" value="radio-refusal">
                </fieldset>
                ${hasTotal ? '<output data-application-total data-fixed-kopecks="0"></output>' : ''}
            </form>
        `);
        await page.addScriptTag({
            path: 'static/shared/application_form.js'
        });
        const locked = page.locator('#locked');
        const normal = page.locator('#normal');
        const refusal = page.locator('#refusal');
        check(await locked.isDisabled(), 'Server-disabled option was enabled on load');
        check(await normal.isEnabled() && await normal.isChecked(), 'Normal selection changed on load');
        check(await page.locator('#readonly').isDisabled(), 'Read-only option was enabled on load');
        await refusal.check();
        check(await locked.isDisabled() && await normal.isDisabled() && !await normal.isChecked(), 'Refusal did not block and clear other options');
        check(await page.locator('#other').isChecked() && await page.locator('#other').isEnabled(), 'Refusal affected another service group');
        check(await page.locator('#radio').isChecked(), 'Refusal affected a radio group');
        if (hasTotal) check((await page.locator('[data-application-total]').textContent()).includes('8,00'), 'Total did not reflect the refusal');
        await refusal.uncheck();
        check(await locked.isDisabled(), 'Server-disabled option was enabled after cancellation');
        check(await normal.isEnabled() && !await normal.isChecked(), 'Normal option was not restored');
        await normal.check();
        if (hasTotal) check((await page.locator('[data-application-total]').textContent()).includes('10,00'), 'Total did not update after reselection');
        check(await page.locator('#readonly').isDisabled(), 'Read-only option was enabled after another group changed');
    }
    return 'PASS: initial disabled state, refusal, other groups, radio and total, with and without total';
}
