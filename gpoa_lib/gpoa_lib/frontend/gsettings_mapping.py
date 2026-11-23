# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows registry names shared by GSettings capture and application."""

WINDOWS_GSETTINGS = {
    'Software/Policies/Microsoft/Windows/Control Panel/Desktop/ScreenSaveActive':
        ('org.mate.screensaver', 'idle-activation-enabled'),
    'Software/Policies/Microsoft/Windows/Control Panel/Desktop/ScreenSaveTimeOut':
        ('org.mate.session', 'idle-delay'),
    'Software/Policies/Microsoft/Windows/Control Panel/Desktop/ScreenSaverIsSecure':
        ('org.mate.screensaver', 'lock-enabled'),
    'Software/Microsoft/Windows/CurrentVersion/Policies/System/Wallpaper':
        ('org.mate.background', 'picture-filename'),
}
