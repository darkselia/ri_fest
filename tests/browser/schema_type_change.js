// Destructive: run only against a disposable festival with synthetic tariff and service fixtures.
// playwright-cli run-code --filename tests/browser/schema_type_change.js
async page => {
    const editUrl = page.url();
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    const root = page.locator('#schema-editor');
    if (!await root.evaluate(el => el.open)) await root.locator('summary').first().click();
    const schema = root.locator('[name="schema"]');
    const hiding = root.locator('[name="schema_hiding"]');
    const fee = () => page.locator('[data-schema-fields] > [data-editor-id]').first();
    const kind = () => fee().locator('[data-control="field_type"] select');
    const initial = await schema.inputValue();
    const initialHiding = await hiding.inputValue();
    const initialRows = JSON.parse(initial);
    const feeId = initialRows[0].id;
    check(initialRows[0].field_type === 'datefee' && initialRows[0].fee_periods.length, 'Missing saved tariff fixture');
    const assertUnchanged = async label => {
        check(await kind().inputValue() === 'datefee', `${label}: select changed`);
        check(await schema.inputValue() === initial, `${label}: schema changed`);
        check(await hiding.inputValue() === initialHiding, `${label}: confirmations changed`);
        check(await fee().getByText('Последний тариф без конечной даты').count() === 1, `${label}: tariff disappeared`);
    };
    for (const cancel of ['button', 'escape', 'outside']) {
        await kind().selectOption('text');
        await assertUnchanged(`${cancel} before cancellation`);
        const confirmation = fee().getByRole('group', {
            name: 'Подтверждение действия'
        });
        check(await confirmation.isVisible(), `${cancel}: no confirmation`);
        if (cancel === 'button') await confirmation.getByRole('button', {
            name: 'Отмена'
        }).click();
        if (cancel === 'escape') await page.keyboard.press('Escape');
        if (cancel === 'outside') await page.mouse.click(2, 2);
        check(await confirmation.count() === 0, `${cancel}: confirmation remained open`);
        await assertUnchanged(cancel);
    }
    await page.getByRole('button', {
        name: 'Сохранить черновик'
    }).click();
    await page.waitForLoadState('networkidle');
    await page.goto(editUrl);
    check(JSON.parse(await schema.inputValue())[0].field_type === 'datefee', 'Canceled change was saved');
    check(JSON.parse(await schema.inputValue())[0].fee_periods.length === initialRows[0].fee_periods.length, 'Canceled tariff was lost');
    if (!await root.evaluate(el => el.open)) await root.locator('summary').first().click();
    await kind().selectOption('text');
    await fee().getByRole('button', {
        name: 'Сменить тип и отменить плату'
    }).click();
    const changed = JSON.parse(await schema.inputValue());
    const confirmed = JSON.parse(await hiding.inputValue()).confirmed;
    check(changed[0].field_type === 'text' && changed[0].fee_periods.length === 0, 'Confirmed type was not applied');
    check(confirmed.filter(id => id === String(feeId)).length === 1, 'Confirmation was not recorded exactly once');
    const afterChange = await schema.inputValue();
    const outline = root.locator('.schema-outline__choose');
    await outline.nth(1).click();
    await outline.nth(0).click();
    check(await schema.inputValue() === afterChange, 'Rendering changed JSON');
    await page.getByRole('button', {
        name: 'Сохранить черновик'
    }).click();
    await page.waitForLoadState('networkidle');
    await page.goto(editUrl);
    const persisted = JSON.parse(await schema.inputValue());
    check(persisted[0].field_type === 'text' && !(persisted[0].fee_periods || []).length, 'Confirmed change was not saved');
    if (!await root.evaluate(el => el.open)) await root.locator('summary').first().click();
    await outline.nth(1).click();
    const serviceCard = page.locator('[data-schema-fields] > [data-editor-id]').nth(1);
    await serviceCard.getByRole('button', {
        name: 'Добавить вариант'
    }).click();
    const services = JSON.parse(await schema.inputValue())[1].services;
    check(services.length === 3 && services.at(-1).is_opt_out && !services[1].is_opt_out, 'New service was not inserted before refusal');
    const afterAdd = await schema.inputValue();
    await outline.nth(0).click();
    await outline.nth(1).click();
    check(await schema.inputValue() === afterAdd, 'Rendering after adding a service changed JSON');
    return 'PASS: cancel, Escape, outside click, saved tariff, confirmation, rendering and service order';
}
