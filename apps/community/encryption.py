import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings


def _fernet():
    material = getattr(settings, 'ANONYMOUS_CHAT_ENCRYPTION_KEY', '') or settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(material.encode('utf-8')).digest())
    return Fernet(key)


def encrypt_chat_message(value):
    return _fernet().encrypt(value.encode('utf-8')).decode('utf-8')


def decrypt_chat_message(value):
    return _fernet().decrypt(value.encode('utf-8')).decode('utf-8')
