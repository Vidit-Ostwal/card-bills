"""Secrets live in the system keychain, never in files or the database."""
import subprocess

import keyring

SERVICE = "card-bills"


def get(name):
    return keyring.get_password(SERVICE, name)


def put(name, value):
    keyring.set_password(SERVICE, name, value)


def delete(name):
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        pass


def delete_all():
    """Deletes every saved secret, including passwords for cards that are no longer listed."""
    while subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE], capture_output=True).returncode == 0:
        pass
