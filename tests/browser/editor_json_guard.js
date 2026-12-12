// Run with: playwright-cli run-code --filename tests/browser/editor_json_guard.js
async page => {
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    await page.goto('about:blank');
    await page.setContent('<form id="form"><input type="hidden" name="data"><details id="editor"><summary>Редактор <span data-block-count>0</span></summary><div><button type="button">Изменить</button></div></details><button type="submit">Сохранить</button></form>');
    await page.addScriptTag({
        path: 'static/admin/editors/schema_controls.js'
    });
    for (const value of ['{broken', '{}', 'null']) {
        const state = await page.evaluate(value => {
            const field = document.querySelector('[name=data]');
            const root = document.querySelector('#editor');
            field.value = value;
            window.resumed = false;
            const valid = window.schemaControls.guardArray(field, root, () => {
                window.resumed = true;
            });
            const canceled = !field.form.dispatchEvent(new Event('submit', {
                bubbles: true,
                cancelable: true
            }));
            return {
                valid,
                canceled,
                value: field.value,
                source: root.querySelector('textarea').value,
                hidden: root.querySelector(':scope > div:last-child').hidden
            };
        }, value);
        check(!state.valid && state.canceled && state.hidden && state.value === value && state.source === value, `Corrupt input not protected: ${value}`);
        await page.getByRole('button', {
            name: 'Применить исправленные данные'
        }).click();
        check(await page.locator('[name=data]').inputValue() === value, 'Invalid recovery overwrote the source');
        await page.locator('#editor textarea').fill('[]');
        await page.getByRole('button', {
            name: 'Применить исправленные данные'
        }).click();
        check(await page.locator('[name=data]').inputValue() === '[]' && await page.evaluate(() => window.resumed), 'Recovery failed');
        check(await page.evaluate(() => document.querySelector('#form').dispatchEvent(new Event('submit', {
            bubbles: true,
            cancelable: true
        }))), 'Form still blocked after recovery');
    }
    check(await page.evaluate(() => window.schemaControls.guardArray(document.querySelector('[name=data]'), document.querySelector('#editor'), () => {})), 'Empty array rejected');
    const readOnly = await page.evaluate(() => {
        const field = document.querySelector('[name=data]');
        const root = document.querySelector('#editor');
        field.value = '{}';
        window.schemaControls.guardArray(field, root, () => {}, false);
        const source = root.querySelector('textarea');
        return source.readOnly && !source.parentElement.parentElement.querySelector('button');
    });
    check(readOnly, 'Read-only editor allowed recovery');
    return 'PASS: JSON guard preserves invalid input, blocks submit and permits explicit recovery';
}
