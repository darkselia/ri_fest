// Run with: playwright-cli run-code --filename tests/browser/editor_limits.js
async page => {
    await page.goto("about:blank");
    await page.setContent('<form id="page_form"><input name="blocks"><button type="submit">Сохранить</button></form>');
    await page.addScriptTag({
        path: "static/admin/editors/schema_controls.js"
    });
    await page.evaluate(() => document.dispatchEvent(new Event("DOMContentLoaded")));
    const form = page.locator("#page_form");
    const field = form.locator('[name="blocks"]');
    const check = () => page.evaluate(() => window.schemaControls.sizeError(document.getElementById("page_form")));
    await field.evaluate(element => element.value = "a".repeat(999999));
    if (await check()) throw Error("A form below the JSON limit was rejected");
    await field.evaluate(element => element.value = "a".repeat(1000001));
    if (!(await check()).includes("1 МБ")) throw Error("JSON limit not reported");
    await field.evaluate(element => element.value = "я".repeat(333334));
    if (!(await check()).includes("Форма слишком большая")) throw Error("Encoded form limit not reported");
    await page.evaluate(() => {
        window.alert = message => window.testAlert = message;
    });
    await form.locator("button").click();
    if (!(await page.evaluate(() => window.testAlert)).includes("остались в редакторе")) throw Error("Missing unsaved-data message");
    if (await field.evaluate(element => element.value.length) !== 333334) throw Error("Input lost");
    const uploadError = await page.evaluate(async () => {
        window.fetch = async () => new Response("<h1>Too large</h1>", {
            status: 413
        });
        try {
            await window.uploadContentFile("/upload", new File(["x"], "x.png"), "image", "csrf");
        } catch (error) {
            return error.message;
        }
        return "";
    });
    if (!uploadError.includes("слишком большой")) throw Error("413 upload not reported");
    return "PASS: UTF-8, encoded form, blocked submit, preserved input and upload 413";
}
