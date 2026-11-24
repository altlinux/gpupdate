#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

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
