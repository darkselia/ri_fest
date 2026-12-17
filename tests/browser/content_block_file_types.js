// Open the page editor before running. This test does not save changes.
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    await page.addInitScript(() => {
        document.addEventListener('DOMContentLoaded', () => {
            const editor = document.querySelector('#content-editor');
            if (!editor) return;
            editor.dataset.imageFormats += ',.sampleimage';
            editor.dataset.tableFormats += ',.sampletable';
        });
    });
    await page.reload();
    await page.evaluate(() => {
        const select = document.querySelector('#block-file-options').content.querySelector('select');
        for (const [id, name] of [
                ['991001', 'example.pdf'],
                ['991002', 'example.PNG'],
                ['991003', 'example.CSV'],
                ['991004', 'example.SAMPLEIMAGE'],
                ['991005', 'example.SAMPLETABLE']
            ]) {
            const option = new Option(name, id);
            option.dataset.filename = name;
            select.add(option);
        }
    });
    await page.locator('[data-block-add]').click();
    const kind = () => page.locator('[data-block-editor] [data-field="kind"]');
    const file = () => page.locator('[data-block-editor] select[id^="page-block-file-"]');
    const selectFile = async id => file().evaluate((select, value) => {
        select.value = value;
        select.dispatchEvent(new Event('change', {
            bubbles: true
        }));
    }, id);
    const state = async () => JSON.parse(await page.locator('[name="blocks"]').inputValue()).at(-1);
    const verify = async (expected, message) => {
        check((await file().inputValue()) === expected && String((await state()).file_id || '') === expected, message);
    };
    await kind().selectOption('file');
    await selectFile('991001');
    await kind().selectOption('image');
    await verify('', 'Document remained selected for image');
    await selectFile('991002');
    await kind().selectOption('file');
    await verify('991002', 'Image was lost when switching to file');
    await kind().selectOption('image');
    await verify('991002', 'Compatible image was lost');
    await kind().selectOption('table');
    await verify('', 'Image remained selected for table');
    await selectFile('991003');
    await kind().selectOption('festival');
    await verify('', 'Table remained selected for festival');
    await selectFile('991002');
    await kind().selectOption('image');
    await verify('991002', 'Festival image was lost');
    await kind().selectOption('text');
    check(String((await state()).file_id) === '991002', 'Switch to text destroyed recoverable file');
    await kind().selectOption('image');
    await verify('991002', 'Switch back from text lost compatible file');
    await selectFile('991004');
    await verify('991004', 'Editor ignored an image format supplied by the server');
    check((await page.locator('[data-block-editor] [data-upload]').getAttribute('accept')).includes('.sampleimage'), 'Image upload formats differ');
    await kind().selectOption('table');
    await selectFile('991005');
    await verify('991005', 'Editor ignored a table format supplied by the server');
    check((await page.locator('[data-block-editor] [data-upload]').getAttribute('accept')).includes('.sampletable'), 'Table upload formats differ');
    return 'PASS: compatible and incompatible files follow block type';
}
