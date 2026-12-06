def remember_dialog(dialog, prefs, key):
    setting = "windows/" + key
    geometry = prefs.value(setting)
    if geometry:
        dialog.restoreGeometry(geometry)
    dialog.finished.connect(lambda: prefs.setValue(setting, dialog.saveGeometry()))
