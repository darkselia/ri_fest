const notificationWarning = document.getElementById("notification-empty");
const notificationCheckboxes = document.querySelectorAll('input[name="subscriptions"]');

if (notificationWarning) {
    notificationCheckboxes.forEach((checkbox) => {
        checkbox.addEventListener("change", () => {
            notificationWarning.hidden = Array.from(notificationCheckboxes).some((item) => item.checked);
        });
    });
}
