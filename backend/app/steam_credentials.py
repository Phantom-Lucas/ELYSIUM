"""Keep user credentials encrypted and separate from public Steam identity data."""

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from .core import AppError, Settings
from .models import SteamApiCredential


def credential_cipher(settings: Settings, user_id: str) -> Fernet:
    # A separate, user-bound key prevents ciphertext from being moved between users.
    key = hmac.new(
        settings.session_secret.encode(), b"elysium:steam-api-key:v1:" + user_id.encode(), hashlib.sha256
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def effective_steam_key(db: Session, settings: Settings, user_id: str) -> str:
    credential = db.get(SteamApiCredential, user_id)
    if credential:
        try:
            return credential_cipher(settings, user_id).decrypt(credential.encrypted_key.encode()).decode()
        except (InvalidToken, ValueError, UnicodeError) as error:
            raise AppError(
                503, "STEAM_KEY_UNREADABLE", "保存的 Steam API Key 无法读取，请在导入页重新填写并保存。"
            ) from error
    return settings.steam_web_api_key


def preview_credential_stamp(settings: Settings, user_id: str, key: str) -> str:
    return settings.sign("steam-import-preview:" + user_id + ":" + key)
