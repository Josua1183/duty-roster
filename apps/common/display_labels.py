def display_label(code, default, overrides):
    if not isinstance(overrides, dict):
        return default
    override = overrides.get(code)
    return override.strip() if isinstance(override, str) and override.strip() else default


def task_display_label(code, default, settings_object=None):
    overrides = getattr(settings_object, "task_label_overrides", {}) if settings_object else {}
    return display_label(code, default, overrides)


def role_display_label(code, default, settings_object=None):
    overrides = getattr(settings_object, "role_label_overrides", {}) if settings_object else {}
    return display_label(code, default, overrides)