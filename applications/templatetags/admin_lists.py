from django import template
from django.http import QueryDict

register = template.Library()


@register.simple_tag
def checked_summary(options):
    selected = [option for option in options if option["checked"]]
    if len(selected) > 1:
        return f"Выбрано: {len(selected)}"
    if selected:
        option = selected[0]
        return option["label"] + (" · Скрыт" if option.get("hidden") else "")
    return ""


@register.simple_tag
def registry_filter_summary(spec):
    return dict(spec.lookup_choices).get(spec.value(), "")


@register.simple_tag
def selected_status(options):
    return next((option["label"] for option in options if option["selected"]), "")


@register.simple_tag
def admin_sort_url(header, opts):
    applications = opts.app_label == "applications" and opts.model_name == "application"
    if header["sorted"]:
        remove = header["ascending"] != applications
        return header["url_remove"] if remove else header["url_toggle"]
    url = header["url_primary"]
    if applications:
        return url
    params = QueryDict(url.removeprefix("?"), mutable=True)
    if ordering := params.get("o"):
        first, *rest = ordering.split(".")
        params["o"] = ".".join([f"-{first.removeprefix('-')}", *rest])
    return f"?{params.urlencode()}"
