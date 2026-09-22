"""Explicit deployment configuration for the standards OIDC adapter."""

import os

from cpdi_api.identity_routes import OIDCConfiguration
from cpdi_config import read_secret_file


def load_customer_identity() -> OIDCConfiguration | None:
    names = (
        "CPDI_OIDC_ISSUER",
        "CPDI_OIDC_CLIENT_ID",
        "CPDI_OIDC_CLIENT_SECRET_FILE",
        "CPDI_OIDC_COOKIE_SECRET_FILE",
        "CPDI_CUSTOMER_PUBLIC_ORIGIN",
    )
    environment = dict(os.environ)
    values = {name: environment.get(name, "").strip() for name in names}
    if not any(values.values()):
        return None
    if not all(values.values()):
        raise ValueError("OIDC_CONFIGURATION_INCOMPLETE")

    def secret(name: str):
        return read_secret_file(
            values[name], production=environment.get("CPDI_ENVIRONMENT") == "production"
        )

    origin = values["CPDI_CUSTOMER_PUBLIC_ORIGIN"]
    return OIDCConfiguration(
        issuer=values["CPDI_OIDC_ISSUER"],
        client_id=values["CPDI_OIDC_CLIENT_ID"],
        client_secret=secret("CPDI_OIDC_CLIENT_SECRET_FILE"),
        cookie_secret=secret("CPDI_OIDC_COOKIE_SECRET_FILE"),
        public_origin=origin,
        callback_url=origin + "/v1/auth/callback",
    )
