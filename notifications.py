import json
import os
import firebase_admin
from firebase_admin import credentials, messaging

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SERVICE_ACCOUNT_PATH = os.path.join(BASE_DIR, "serviceAccountKey.json")

_initialized = False


def _init_firebase() -> bool:
    global _initialized
    if _initialized:
        return True

    env_json = os.getenv("FIREBASE_CREDENTIALS_JSON")
    if env_json:
        cred = credentials.Certificate(json.loads(env_json))
        firebase_admin.initialize_app(cred)
        _initialized = True
        return True

    if not os.path.exists(SERVICE_ACCOUNT_PATH):
        print("[FCM WARNING] لم يتم العثور على serviceAccountKey.json أو FIREBASE_CREDENTIALS_JSON")
        return False

    cred = credentials.Certificate(SERVICE_ACCOUNT_PATH)
    firebase_admin.initialize_app(cred)
    _initialized = True
    return True


def send_push_notification(
    token: str | None,
    title: str,
    body: str,
    data: dict[str, str] | None = None,
) -> bool:
    if not token:
        return False
    if not _init_firebase():
        return False
    try:
        message = messaging.Message(
            token=token,
            notification=messaging.Notification(title=title, body=body),
            data={k: str(v) for k, v in (data or {}).items()},
            android=messaging.AndroidConfig(
                priority="high",
                notification=messaging.AndroidNotification(
                    channel_id="med_doses_channel",
                    sound="default",
                ),
            ),
        )
        response = messaging.send(message)
        print(f"[FCM SENT] {title} -> {response}")
        return True
    except Exception as exc:
        print(f"[FCM ERROR] {exc}")
        return False