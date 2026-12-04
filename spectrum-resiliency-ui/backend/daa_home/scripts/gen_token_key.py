#!/usr/bin/env python3
"""Print a new Fernet key for [security] token_encryption_key in the secrets cfg. Run once at install."""
from cryptography.fernet import Fernet

print(Fernet.generate_key().decode())
