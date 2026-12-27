"""Verified HTTPS defaults for the Windows agent's aiohttp and openJiuwen clients."""

import ssl

import certifi

CRYPT_E_ASN1_BADTAG = -2146881269


def verified_context() -> ssl.SSLContext:
    try:
        return ssl.create_default_context()
    except OSError as error:
        if getattr(error, "winerror", None) != CRYPT_E_ASN1_BADTAG:
            raise
        context = ssl.create_default_context(cafile=certifi.where())
        context.openskydive_bundled_certificates = True
        return context
