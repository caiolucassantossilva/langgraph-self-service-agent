"""Emite um token de desenvolvimento para uma pessoa do seed. Não serve para produção.

Uso: `make token` ou `make token WHO=paula.viana` (operadora). O token vale 8 horas.
"""

import argparse
import asyncio

from self_service_agent.api.auth import issue_token
from self_service_agent.infra.db import create_engine, create_sessions
from self_service_agent.infra.directory import find_active_principal
from self_service_agent.infra.seed import seed_id
from self_service_agent.settings import get_settings


async def main(handle: str) -> None:
    settings = get_settings()
    if settings.environment == "production":
        raise SystemExit("Este script emite tokens sem senha e não roda em produção.")
    if settings.jwt_secret is None:
        raise SystemExit("Defina APP_JWT_SECRET no .env. Gere um com: openssl rand -hex 32")
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        principal = await find_active_principal(create_sessions(engine), seed_id("user", handle))
    finally:
        await engine.dispose()
    if principal is None:
        raise SystemExit(f"{handle!r} não existe ou não está ativo. Rodou `make seed`?")
    print(issue_token(principal, settings.jwt_secret))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Emite um token de desenvolvimento.")
    parser.add_argument("--user", default="ana.souza", help="identificador no seed")
    asyncio.run(main(parser.parse_args().user))
