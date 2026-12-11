import base64
import hashlib

from django.conf import settings
from cryptography.fernet import Fernet


def _fernet():
    configured = getattr(settings, 'SESSION_NOTE_ENCRYPTION_KEY', '')
    material = configured or settings.SECRET_KEY
    digest = hashlib.sha256(material.encode('utf-8')).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_note(value):
    return _fernet().encrypt(value.encode('utf-8')).decode('utf-8')


def decrypt_note(value):
    return _fernet().decrypt(value.encode('utf-8')).decode('utf-8')
