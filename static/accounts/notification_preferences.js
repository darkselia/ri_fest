const preferencesForm = document.querySelector("[data-notification-preferences]");
const notificationWarning = document.getElementById("notification-empty");

if (preferencesForm && notificationWarning) {
    const checkboxes = [...preferencesForm.querySelectorAll('input[name="subscriptions"]')];
    const status = document.querySelector("[data-notification-save-status]");
    const reloadLink = document.querySelector("[data-notification-reload]");
    const retryButton = document.querySelector("[data-notification-retry]");
    const snapshot = preferencesForm.elements.snapshot;
    const selection = () => JSON.stringify(checkboxes.filter((item) => item.checked).map((item) => item.value));
    let savedSelection = selection();
    let saving = false;
    let conflict = false;

    const warnBeforeLeaving = (event) => {
        event.preventDefault();
        event.returnValue = true;
    };
    const updateLeaveWarning = () => {
        if (selection() !== savedSelection) {
            window.addEventListener("beforeunload", warnBeforeLeaving);
        } else {
            window.removeEventListener("beforeunload", warnBeforeLeaving);
        }
    };

    const showStatus = (text) => {
        status.hidden = false;
        status.textContent = text;
    };

    const save = async () => {
        notificationWarning.hidden = checkboxes.some((item) => item.checked);
        updateLeaveWarning();
        if (saving || conflict) return;
        retryButton.hidden = true;
        saving = true;
        try {
            while (selection() !== savedSelection) {
                const submittedSelection = selection();
                showStatus("Сохраняем…");
                const response = await fetch(preferencesForm.action, {
                    method: "POST",
                    headers: {
                        Accept: "application/json"
                    },
                    body: new FormData(preferencesForm),
                });
                if (response.status === 409) {
                    conflict = true;
                    showStatus("Настройки изменились. Обновите страницу и повторите выбор.");
                    reloadLink.hidden = false;
                    reloadLink.addEventListener("click", () => {
                        window.removeEventListener("beforeunload", warnBeforeLeaving);
                    }, {
                        once: true
                    });
                    checkboxes.forEach((item) => {
                        item.disabled = true;
                    });
                    return;
                }
                if (!response.ok) throw new Error("Could not save notification preferences");
                const result = await response.json();
                snapshot.value = result.snapshot;
                savedSelection = submittedSelection;
            }
            showStatus("Настройки сохранены.");
        } catch {
            savedSelection = null;
            showStatus("Не удалось сохранить изменения. Проверьте соединение и повторите попытку.");
            retryButton.hidden = false;
        } finally {
            saving = false;
            updateLeaveWarning();
        }
    };

    retryButton.addEventListener("click", save);
    checkboxes.forEach((checkbox) => {
        checkbox.disabled = false;
        checkbox.addEventListener("change", save);
    });
}
