"""Polar 2026-10. Signed notifications invalidate results, never confer access.

https://polar.sh/docs/integrate/webhooks/delivery
https://polar.sh/docs/api-reference/2026-10/checkouts/create-checkout-session
"""

import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import Depends, Request
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from cpdi_api.identity_routes import _private_response, resolve_customer_session
from cpdi_api.security import _customer_cookie, require_idempotency
from cpdi_contracts import Conflict, DependencyUnavailable, Forbidden

API_VERSION = "2026-10"
PRICE = 9900
logger = logging.getLogger(__name__)


def unavailable():
    return DependencyUnavailable("No se pudo verificar la suscripción.", code="BILLING_UNAVAILABLE")


def read_secret(key):
    path = Path(os.environ[key])
    if (
        not path.is_absolute()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_mode & 0o077
    ):
        raise ValueError("BILLING_SECRET_FILE_INVALID")
    value = path.read_text().strip()
    if len(value) < 24:
        raise ValueError("BILLING_SECRET_INVALID")
    return value


class Polar:
    def __init__(self, origin):
        self.origin = origin
        self.product = str(UUID(os.environ["TRAZA_POLAR_PRODUCT"]))
        self.organization = str(UUID(os.environ["TRAZA_POLAR_ORGANIZATION"]))
        self.secret = read_secret("TRAZA_POLAR_TOKEN_FILE")
        self.webhook = Webhook(read_secret("TRAZA_POLAR_WEBHOOK_FILE"))
        self.sandbox = os.environ["TRAZA_POLAR_ENVIRONMENT"] == "sandbox"
        # The local Polar CLI signs the event but has no endpoint API version.
        self.cli_webhooks = (
            self.sandbox
            and os.getenv("CPDI_ENVIRONMENT") == "development"
            and os.getenv("TRAZA_POLAR_CLI") == "1"
        )
        self.base = (
            "https://sandbox-api.polar.sh/v1/" if self.sandbox else "https://api.polar.sh/v1/"
        )
        self.lock = threading.Lock()
        self.cache = {}
        self.epoch = 0
        self.sales_lock = threading.Lock()
        self.sales_until = 0.0
        self.sales_ready = False

    def accepts_payments(self, *, force=False):
        # Cache only the yes/no decision. The public plan never exposes seller details.
        with self.sales_lock:
            if not force and time.monotonic() < self.sales_until:
                return self.sales_ready
            self.sales_ready = False
            try:
                organizations = self.call("organizations/").get("items", [])
                for organization in organizations:
                    if organization.get("id") == self.organization:
                        features = organization.get("capabilities") or {}
                        self.sales_ready = (
                            features.get("checkout_payments") is True
                            and features.get("subscription_renewals") is True
                        )
                        break
            except DependencyUnavailable:
                self.sales_until = time.monotonic() + 10
                return False
            self.sales_until = time.monotonic() + 60
            return self.sales_ready

    def call(self, path, *, body=None, params=None, missing=False):
        try:
            response = httpx.request(
                "GET" if body is None else "POST",
                self.base + path,
                headers={
                    "Authorization": "Bearer " + self.secret,
                    "Polar-Version": API_VERSION,
                    "Accept": "application/json",
                    "User-Agent": "Traza/1.0 (+" + self.origin + ")",
                },
                params=params,
                json=body,
                timeout=5,
                follow_redirects=False,
            )
            if response.status_code == 404 and missing:
                return None
            if not response.is_success or response.headers.get("polar-version") != API_VERSION:
                # Never log the body, user-supplied values, checkout URL or customer ID.
                invalid = []
                if response.status_code == 422:
                    payload = response.json()
                    details = payload.get("detail") if isinstance(payload, dict) else None
                    if isinstance(details, list):
                        for item in details:
                            if isinstance(item, dict) and isinstance(item.get("loc"), list):
                                invalid.extend(
                                    k
                                    for k in item["loc"]
                                    if isinstance(k, str) and k in (body or {})
                                )
                logger.warning(
                    "TRAZA_POLAR_REJECTED operation=%s status=%d fields=%s",
                    path.split("/")[0],
                    response.status_code,
                    invalid,
                )
                raise unavailable()
            data = response.json()
            if not isinstance(data, dict):
                raise unavailable()
            return data
        except (httpx.HTTPError, ValueError):
            raise unavailable() from None

    def invalidate(self):
        # Events can repeat or arrive out of order. Invalidate in-flight reads too.
        with self.lock:
            self.epoch += 1
            self.cache.clear()

    def status(self, account, force=False):
        external = account["external_id"]
        with self.lock:
            generation = self.epoch
            expiry, cached = self.cache.get(external, (0, None))
            if not force and time.monotonic() < expiry:
                return cached
        customer = self.call(f"customers/external/{external}/state", missing=True)
        result = {
            "status": "inactive",
            "access": False,
            "period_end": None,
            "portal": False,
            "canceling": False,
        }
        if customer is not None:
            if (
                customer.get("organization_id") != self.organization
                or customer.get("external_id") != external
                or customer.get("deleted_at")
                or not isinstance(customer.get("active_subscriptions"), list)
            ):
                raise unavailable()
            result["portal"] = True
            for item in customer["active_subscriptions"]:
                if item.get("product_id") != self.product:
                    continue
                if item.get("status") != "active":
                    result["status"] = "payment_required"
                    continue
                try:
                    end = datetime.fromisoformat(item["current_period_end"])
                    if item.get("ends_at"):
                        end = min(end, datetime.fromisoformat(item["ends_at"]))
                    remaining = (end - datetime.now(UTC)).total_seconds()
                except (ValueError, KeyError, TypeError):
                    raise unavailable() from None
                if (
                    remaining > 0
                    and item.get("recurring_interval") == "month"
                    and item.get("currency") == "usd"
                ):
                    result.update(
                        status="active",
                        access=True,
                        period_end=end.isoformat(),
                        canceling=bool(item["cancel_at_period_end"]),
                    )
                    break
        with self.lock:
            if generation != self.epoch:
                raise unavailable()
            if len(self.cache) > 4096:
                self.cache.clear()
            self.cache[external] = (
                time.monotonic() + (min(60, remaining) if result["access"] else 5),
                result,
            )
        return result

    def redirect(self, data, field):
        url = data.get(field, "")
        host = urlsplit(url)
        allowed = (
            {"sandbox.polar.sh", "sandbox-checkout.polar.sh"}
            if self.sandbox
            else {"polar.sh", "checkout.polar.sh"}
        )
        if host.scheme != "https" or host.netloc not in allowed:
            raise unavailable()
        return _private_response({"url": url})

    def checkout(self, account, context, state):
        if not self.accepts_payments(force=True):
            raise unavailable()
        external = account["external_id"]
        status = self.status(account, force=True)
        if status["access"] or status["status"] != "inactive":
            raise Conflict("Revisa tu suscripción actual.", code="SUBSCRIPTION_EXISTS")
        params = {"external_customer_id": external, "product_id": self.product, "limit": 10}
        if status["portal"]:
            subs = self.call("subscriptions/", params=params)
            if any(
                s["status"] not in {"canceled", "incomplete_expired", "trial_ended"}
                for s in subs["items"]
            ):
                raise Conflict("Gestiona el pago desde Polar.", code="SUBSCRIPTION_EXISTS")
        # Before the first purchase, filtering by customer can omit a still-open
        # checkout. Look up the exact session first, including after a browser retry.
        previous = []
        if account["checkout_id"]:
            saved_id = str(UUID(account["checkout_id"]))
            saved = self.call(f"checkouts/{saved_id}")
            if saved.get("id") != saved_id:
                raise unavailable()
            previous.append(saved)
        # Reconcile an uncertain create even if the customer does not yet exist.
        # Never resume a session belonging to another workspace or price.
        if account["attempt_at"] and (not previous or previous[0]["status"] == "expired"):
            recent = self.call("checkouts/", params={"product_id": self.product, "limit": 100})
            previous.extend(
                item for item in recent["items"] if item.get("external_customer_id") == external
            )
        checkout = None
        for item in previous:
            if (
                item.get("external_customer_id") != external
                or item.get("organization_id") != self.organization
            ):
                raise unavailable()
            if item["status"] == "confirmed" or (
                item["status"] == "succeeded" and not status["portal"]
            ):
                raise Conflict("Pago pendiente.", code="CHECKOUT_PENDING")
            if item["status"] == "open":
                checkout = item
                break
        if not checkout:
            with state.write(context) as session:
                session.identity.checkout(context, None)
            checkout = self.call(
                "checkouts/",
                body={
                    "products": [self.product],
                    "external_customer_id": external,
                    "customer_email": account["email"],
                    "allow_discount_codes": False,
                    "allow_trial": False,
                    "currency": "usd",
                    "success_url": self.origin + "/suscripcion?retorno=1",
                    "return_url": self.origin + "/suscripcion",
                },
            )
        if (
            checkout.get("external_customer_id") != external
            or checkout.get("product_id") != self.product
            or checkout.get("organization_id") != self.organization
            or checkout.get("amount") != PRICE
            or checkout.get("currency") != "usd"
            or checkout.get("status") != "open"
        ):
            raise unavailable()
        if account["checkout_id"] != checkout["id"]:
            with state.write(context) as session:
                session.identity.checkout(context, checkout["id"])
        return self.redirect(checkout, "url")


def require_subscription(request, state, context):
    if request.method in {"GET", "HEAD", "OPTIONS"} or request.url.path.startswith(
        ("/v1/billing/", "/v1/identity/members/")
    ):
        return
    require_workspace_subscription(request, state, context)


def require_workspace_subscription(request, state, context):
    if not context.tenant_id or context.tenant_id == "cpdi-default":
        return
    with state.read(context) as session:
        account = session.identity.billing(context)
    if account:
        polar = request.app.state.commerce
        if not polar or not polar.status(account)["access"]:
            raise Forbidden(
                "Activa la suscripción de tu organización.", code="SUBSCRIPTION_REQUIRED"
            )


def register_commerce(app, services, security):
    env = os.getenv("TRAZA_POLAR_ENVIRONMENT")
    if env and (env not in {"sandbox", "production"} or not services.customer_identity):
        raise ValueError("BILLING_CONFIG_INVALID")
    polar = Polar(services.customer_identity.public_origin) if env else None
    app.state.commerce = polar
    state = services.application_state

    def account_for(request, owner=False):
        if not polar:
            raise unavailable()
        principal = resolve_customer_session(request, state)
        ctx = security.read_context(request, principal)
        with state.read(ctx) as session:
            account = session.identity.billing(ctx)
        can_manage = bool(
            account
            and account["owner_id"] == principal.principal_id
            and "workspace_admin" in principal.roles
        )
        if owner and not can_manage:
            raise Forbidden("Solo el titular puede gestionar pagos.", code="BILLING_OWNER_REQUIRED")
        return account, principal, can_manage

    @app.get("/v1/auth/plan", operation_id="billing.plan")
    def plan():
        return _private_response(
            {
                "enabled": bool(polar),
                "payments": bool(polar and polar.accepts_payments()),
                "sandbox": bool(polar and polar.sandbox),
                "price": PRICE,
                "currency": "usd",
                "interval": "month",
            }
        )

    @app.get(
        "/v1/billing/status",
        operation_id="billing.status",
        dependencies=[Depends(_customer_cookie)],
    )
    def billing_status(request: Request):
        account, _, owner = account_for(request)
        if not account:
            return _private_response({"status": "managed", "access": True, "owner": False})
        return _private_response({**polar.status(account), "owner": owner})

    @app.post(
        "/v1/billing/checkout",
        operation_id="billing.checkout",
        dependencies=[Depends(_customer_cookie)],
    )
    def checkout(request: Request, key: str = Depends(require_idempotency)):
        account, principal, _ = account_for(request, True)
        return polar.checkout(account, security.mutation_context(request, principal, key), state)

    @app.post(
        "/v1/billing/portal",
        operation_id="billing.portal",
        dependencies=[Depends(_customer_cookie)],
    )
    def portal(request: Request, key: str = Depends(require_idempotency)):
        account, _, _ = account_for(request, True)
        session = polar.call(
            "customer-sessions/",
            body={
                "external_customer_id": account["external_id"],
                "return_url": polar.origin + "/suscripcion",
            },
        )
        return polar.redirect(session, "customer_portal_url")

    @app.post("/v1/billing/webhook", operation_id="billing.webhook")
    async def notify(request: Request):
        if not polar:
            raise unavailable()
        try:
            event = polar.webhook.verify(await request.body(), dict(request.headers))
        except (WebhookVerificationError, ValueError, KeyError, TypeError):
            raise Forbidden("Firma inválida.", code="POLAR_SIGNATURE_INVALID") from None
        version = request.headers.get("webhook-api-version")
        if not isinstance(event, dict) or (
            version != API_VERSION and not (version is None and polar.cli_webhooks)
        ):
            raise Forbidden("Versión inválida.", code="POLAR_VERSION_INVALID")
        polar.invalidate()
        return _private_response({"received": True})
