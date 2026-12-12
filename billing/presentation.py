from django.utils.formats import number_format

BALANCE_LABELS = {
    "due": "К доплате",
    "overpaid": "Переплата",
    "settled": "Полностью оплачено",
}


def balance_presentation(due, overpaid):
    if due:
        state, amount = "due", due
    elif overpaid:
        state, amount = "overpaid", overpaid
    else:
        state, amount = "settled", None
    return {
        "state": state,
        "label": BALANCE_LABELS[state],
        "labels": BALANCE_LABELS,
        "amount_display": f"{number_format(amount, decimal_pos=2, force_grouping=True)} ₽"
        if amount is not None
        else "",
    }


def present_financial_totals(totals):
    return {
        **totals,
        "balance": balance_presentation(totals["due"], totals["overpaid"]),
    }
