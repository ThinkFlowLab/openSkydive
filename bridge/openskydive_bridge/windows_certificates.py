"""Use public roots when Windows cannot decode one certificate store."""

import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from threading import Event

CRYPT_E_ASN1_BADTAG = -2146881269
_STORE_LOADER = "_load_windows_store_certs"


@contextmanager
def windows_certificates() -> Iterator[Event]:
    used_bundle = Event()
    if "enum_certificates" not in vars(ssl):
        yield used_bundle
        return

    # CPython 3.11–3.13 calls this once per store before loading SSL_CERT_FILE.
    read_store = getattr(ssl.SSLContext, _STORE_LOADER)

    def load(context: ssl.SSLContext, storename: str, purpose: ssl.Purpose) -> bytearray | None:
        try:
            return read_store(context, storename, purpose)
        except OSError as error:
            if purpose != ssl.Purpose.SERVER_AUTH or getattr(error, "winerror", None) != CRYPT_E_ASN1_BADTAG:
                raise
            context.load_verify_locations(cafile=import_module("certifi").where())
            used_bundle.set()
            return None

    # The agent builds clients in worker threads inside this dedicated bridge process.
    setattr(ssl.SSLContext, _STORE_LOADER, load)
    try:
        yield used_bundle
    finally:
        setattr(ssl.SSLContext, _STORE_LOADER, read_store)
