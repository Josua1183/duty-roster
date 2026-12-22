from django import template

from apps.common.display_labels import display_label

register = template.Library()


@register.filter
def role_label(employee, overrides):
    if employee is None:
        return ""
    return display_label(
        employee.role_type,
        employee.get_role_type_display(),
        overrides,
    )