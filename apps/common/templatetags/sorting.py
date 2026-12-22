from urllib.parse import urlencode

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def sort_url(context, key):
    request = context["request"]
    params = request.GET.copy()
    current_sort = context.get("sort_key", "")
    current_dir = context.get("sort_dir", "asc")
    params["sort"] = key
    params["dir"] = "desc" if key == current_sort and current_dir == "asc" else "asc"
    return f"{request.path}?{urlencode(params, doseq=True)}"
