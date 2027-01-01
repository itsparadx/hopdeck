"""Passwords, kept only in the operating system's keychain."""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from hopdeck.errors import HopdeckError

SERVICE = "hopdeck"


def _unavailable(error: KeyringError) -> HopdeckError:
    return HopdeckError(f"Your system keychain is not available ({error}). Use an SSH key instead.")


def get_password(name: str, service: str = SERVICE) -> str | None:
    try:
        return keyring.get_password(service, name)
    except KeyringError as error:
        raise _unavailable(error) from error


def set_password(name: str, password: str) -> None:
    try:
        keyring.set_password(SERVICE, name, password)
    except KeyringError as error:
        raise _unavailable(error) from error


def delete_password(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass
    except KeyringError as error:
        raise _unavailable(error) from error
