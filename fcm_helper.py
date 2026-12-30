import os
from pathlib import Path
import firebase_admin
from firebase_admin import credentials, messaging

_BASE_DIR = Path(__file__).resolve().parent
_KEY_PATH = Path(os.environ.get("FIREBASE_SERVICE_ACCOUNT", _BASE_DIR / "firebase_key.json"))
_init = False

def init_fcm():
    global _init
    if _init:
        return True
    if not _KEY_PATH.is_file():
        return False
    try:
        try:
            firebase_admin.get_app()
        except ValueError:
            firebase_admin.initialize_app(credentials.Certificate(str(_KEY_PATH)))
        _init = True
        return True
    except Exception as exc:
        print("FCM init skipped:", exc)
        return False

def send_welcome_push(fcm_token: str):
    if not fcm_token or not init_fcm():
        return False
    try:
        message = messaging.Message(
            notification=messaging.Notification(
                title="Welcome to ZX OM FF",
                body="Your account is ready. Join matches, earn coins and track room alerts."
            ),
            token=fcm_token,
            webpush=messaging.WebpushConfig(notification=messaging.WebpushNotification(
                icon="/static/images/zx-icon-192.png",
                badge="/static/images/zx-icon-monochrome.png"
            ))
        )
        messaging.send(message)
        return True
    except Exception as exc:
        print("FCM send error:", exc)
        return False


def get_auth_app():
    """Firebase app for verifying login ID tokens. Returns (app, has_service_account)."""
    if init_fcm():
        return firebase_admin.get_app(), True
    try:
        return firebase_admin.get_app("auth-only"), False
    except ValueError:
        pass

    from google.auth.credentials import AnonymousCredentials

    class _PublicOnly(credentials.Base):
        def get_credential(self):
            return AnonymousCredentials()

    project_id = os.environ.get("FIREBASE_PROJECT_ID", "tunament-4abb3")
    app = firebase_admin.initialize_app(_PublicOnly(), {"projectId": project_id}, name="auth-only")
    return app, False
