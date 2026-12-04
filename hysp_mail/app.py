"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from hysp_mail.config.settings import get_settings
from hysp_mail.features.mailing.resend_keys import assert_no_env_collisions


def create_app() -> FastAPI:
    settings = get_settings()
    assert_no_env_collisions(settings.all_supported_domains())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield

    app = FastAPI(title="hysp-mail API", version="0.1.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def managed_mail_no_store(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/internal/managed-mail", "/api/v1/managed-mail")):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    from hysp_mail.routers import admin as admin_router
    from hysp_mail.routers import aliases as aliases_router
    from hysp_mail.routers import auth as auth_router
    from hysp_mail.routers import config as config_router
    from hysp_mail.routers import delegations as delegations_router
    from hysp_mail.routers import email_rules as email_rules_router
    from hysp_mail.routers import ext_inbox as ext_inbox_router
    from hysp_mail.routers import ext_mailbox as ext_mailbox_router
    from hysp_mail.routers import ext_system as ext_system_router
    from hysp_mail.routers import forwarding as forwarding_router
    from hysp_mail.routers import group_aliases as group_aliases_router
    from hysp_mail.routers import groups as groups_router
    from hysp_mail.routers import internal_managed_content as internal_managed_content_router
    from hysp_mail.routers import internal_managed_mail as internal_managed_mail_router
    from hysp_mail.routers import mail as mail_router
    from hysp_mail.routers import managed_sso as managed_sso_router
    from hysp_mail.routers import personal_api_keys as personal_api_keys_router
    from hysp_mail.routers import webhooks as webhooks_router

    app.include_router(auth_router.router)
    app.include_router(ext_inbox_router.router)
    app.include_router(ext_mailbox_router.router)
    app.include_router(ext_system_router.router)
    app.include_router(webhooks_router.router)
    app.include_router(config_router.router)
    app.include_router(mail_router.router)
    app.include_router(groups_router.router)
    app.include_router(group_aliases_router.router)
    app.include_router(internal_managed_mail_router.router)
    app.include_router(internal_managed_content_router.router)
    app.include_router(managed_sso_router.internal_router)
    app.include_router(managed_sso_router.router)
    app.include_router(forwarding_router.router)
    app.include_router(email_rules_router.router)
    app.include_router(aliases_router.router)
    app.include_router(delegations_router.router)
    app.include_router(personal_api_keys_router.router)
    app.include_router(admin_router.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "service": "hysp-mail"}

    return app
