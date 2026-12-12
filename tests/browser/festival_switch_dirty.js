// Run with: playwright-cli run-code --filename tests/browser/festival_switch_dirty.js
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    await page.goto('about:blank');
    await page.setContent(`<form id="switch"><div data-auto-select><select name="festival"><option value="1">Первый</option><option value="2">Второй</option></select></div><div data-festival-switch hidden><button type="button" data-switch-cancel>Остаться</button><button type="button" data-switch-confirm>Переключить</button></div></form>
        <form data-application-form><input name="csrfmiddlewaretoken" type="hidden" value="token"><input name="field_1" value="Исходно"><input name="field_2" type="checkbox" value="1"><input name="field_3" type="radio" value="a" checked><input name="field_3" type="radio" value="b"></form>`);
    await page.evaluate(() => {
        window.submissions = [];
        document.querySelector('#switch').addEventListener('submit', event => {
            event.preventDefault();
            window.submissions.push(event.target.festival.value);
        });
    });
    await page.addScriptTag({
        path: 'static/shared/application_form.js'
    });
    const festival = page.locator('#switch select');
    const text = page.locator('[name=field_1]');
    const panel = page.locator('[data-festival-switch]');
    await text.fill('Изменено');
    await festival.selectOption('2');
    check(await panel.isVisible() && await festival.inputValue() === '1', 'Changed text did not show confirmation');
    await panel.locator('[data-switch-cancel]').click();
    check(await text.inputValue() === 'Изменено' && !await panel.isVisible(), 'Cancel lost answers');
    await text.fill('Исходно');
    await festival.selectOption('2');
    check(!await panel.isVisible() && await page.evaluate(() => window.submissions.length === 1), 'Restored text still warned');
    await page.locator('[name=field_2]').check();
    await festival.selectOption('1');
    check(await panel.isVisible(), 'Checkbox change did not warn');
    await panel.locator('[data-switch-cancel]').click();
    await page.locator('[name=field_2]').uncheck();
    await page.locator('[name=field_3][value=b]').check();
    await festival.selectOption('1');
    check(await panel.isVisible(), 'Radio change did not warn');
    await panel.locator('[data-switch-cancel]').click();
    await page.locator('[name=field_3][value=a]').check();
    await page.evaluate(() => {
        document.querySelector('[name=field_1]').value = 'Программно';
    });
    await festival.selectOption('1');
    check(await panel.isVisible(), 'Programmatic change did not warn');
    await panel.locator('[data-switch-confirm]').click();
    check(await page.evaluate(() => window.submissions.join(',') === '2,1'), 'Confirmed switch was not submitted');
    return 'PASS: actual changes, restoration, checkbox, radio, programmatic change and cancel';
}
