import os
from flask import current_app

DEFAULT_ICON_URL = "/static/images/logo.png?v=pngfix"

def get_notification_icon_url():
    try:
        static_folder = current_app.static_folder
        candidate = os.path.join(static_folder, "uploads", "branding", "logo_b9440fb78c.png")
        if os.path.isfile(candidate):
            mtime = int(os.path.getmtime(candidate))
            return f"/static/uploads/branding/logo_b9440fb78c.png?v={mtime}"
    except Exception:
        pass
    return DEFAULT_ICON_URL
