"""The app's own entries in the desktop shell: icons, shortcuts, app identity.

``icon_utils`` sets the window and taskbar icons and writes the Start-menu, Desktop and
applications-menu entries; ``msix_redirection`` reaches the real folders when a Microsoft
Store Python redirects writes into a private container; ``relauncher`` is the detached
helper that restarts the app and finishes a pending update once the old process is gone;
``desktop_log`` is the app's file log, installed before anything else can fail;
``native_dialog`` shows the operating system's own message box while no window exists;
and ``bar_placement`` holds where the bar sits on screen and its saved position.
"""
