import os
import firebase_admin
from firebase_admin import credentials, messaging

_KEY_PATH = os.path.join(os.path.dirname(__file__), "firebase_key.json")
_init = False

def init_fcm():
    global _init
    if _init or not os.path.exists(_KEY_PATH):
        return _init
    try:
        cred = credentials.Certificate(_KEY_PATH)
        firebase_admin.initialize_app(cred)
        _init = True
    except Exception as e:
        print("FCM init skipped:", e)
    return _init

def send_welcome_push(fcm_token: str):
    if not fcm_token or not init_fcm():
        return False
    try:
        msg = messaging.Message(
            notification=messaging.Notification(
                title="Welcome to ZX ESPROT",
                body="Your account is ready. Join matches, earn coins & track room alerts."
            ),
            token=fcm_token,
        )
        messaging.send(msg)
        return True
    except Exception as e:
        print("FCM send error:", e)
        return False
