"""Dados sintéticos determinísticos da Nexo ERP.

Para a mesma data de referência, o seed gera sempre os mesmos dados, com os mesmos IDs:
eles derivam de `uuid5` e de um gerador aleatório com semente fixa. As datas são
relativas à data de referência, para as jornadas ("vence daqui a 5 dias") continuarem
fazendo sentido em qualquer dia.

Uso: `make seed` ou `python -m self_service_agent.infra.seed [--reference-date AAAA-MM-DD]`.
Apaga e recria todos os dados de domínio. Recusa rodar em produção.
"""

import argparse
import asyncio
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncSession

from self_service_agent.domain.models import (
    ContractStatus,
    InvoiceStatus,
    UserRole,
    UserStatus,
)
from self_service_agent.infra.db import create_engine, create_sessions
from self_service_agent.infra.tables import (
    Base,
    ContractModuleRow,
    ContractRow,
    CreditRow,
    InvoiceRow,
    TenantRow,
    UserRow,
)
from self_service_agent.settings import get_settings

_NAMESPACE = UUID("3f0e7a52-1c55-4b8e-9d1e-6a4f0c2b9e71")
_RANDOM_SEED = 42


def seed_id(kind: str, key: str) -> UUID:
    """ID estável de um registro do seed, útil para os testes."""
    return uuid5(_NAMESPACE, f"{kind}:{key}")


@dataclass(frozen=True)
class _TenantSpec:
    slug: str
    name: str
    invoice_numbers: range
    modules: tuple[tuple[str, str, int], ...]  # código, nome, licenças
    # nome, e-mail (antes do @), papel, status
    users: tuple[tuple[str, str, UserRole, UserStatus], ...]


_ADMIN, _USER = UserRole.CUSTOMER_ADMIN, UserRole.CUSTOMER_USER
_ACTIVE, _LOCKED, _DISABLED = UserStatus.ACTIVE, UserStatus.LOCKED, UserStatus.DISABLED

# Os dois primeiros clientes têm a fatura 1042, para os testes de isolamento terem valor.
TENANTS = (
    _TenantSpec(
        slug="aurora",
        name="Panificadora Aurora Ltda",
        invoice_numbers=range(1031, 1051),
        modules=(("FIN", "Financeiro", 50), ("FIS", "Fiscal", 20), ("EST", "Estoque", 10)),
        users=(
            ("Ana Souza", "ana.souza", _ADMIN, _ACTIVE),
            ("Bruno Lima", "bruno.lima", _USER, _ACTIVE),
            ("Carla Dias", "carla.dias", _USER, _LOCKED),
            ("Diego Rocha", "diego.rocha", _USER, _ACTIVE),
            ("Elisa Prado", "elisa.prado", _USER, _DISABLED),
        ),
    ),
    _TenantSpec(
        slug="rota-norte",
        name="Rota Norte Logística S.A.",
        invoice_numbers=range(1036, 1056),
        modules=(("FIN", "Financeiro", 30), ("FRT", "Gestão de Frota", 40)),
        users=(
            ("Fábio Nunes", "fabio.nunes", _ADMIN, _ACTIVE),
            ("Gabriela Melo", "gabriela.melo", _ADMIN, _LOCKED),
            ("Heitor Alves", "heitor.alves", _USER, _ACTIVE),
            ("Isabela Costa", "isabela.costa", _USER, _LOCKED),
        ),
    ),
    _TenantSpec(
        slug="bem-viver",
        name="Clínica Bem Viver",
        invoice_numbers=range(2001, 2021),
        modules=(("FIN", "Financeiro", 15), ("RH", "Folha e RH", 25)),
        users=(
            ("Joana Freitas", "joana.freitas", _ADMIN, _ACTIVE),
            ("Lucas Pires", "lucas.pires", _USER, _ACTIVE),
            ("Marina Teles", "marina.teles", _USER, _ACTIVE),
            ("Otávio Ramos", "otavio.ramos", _USER, _LOCKED),
        ),
    ),
)

OPERATORS = (("Paula Viana", "paula.viana"), ("Rafael Torres", "rafael.torres"))


@dataclass
class SeedData:
    rows: dict[type[Base], list[dict[str, Any]]] = field(default_factory=dict)

    def add(self, table: type[Base], **values: Any) -> None:
        self.rows.setdefault(table, []).append(values)


def build_seed(reference_date: date) -> SeedData:
    rng = random.Random(_RANDOM_SEED)  # noqa: S311  # dados de teste, não criptografia
    data = SeedData()

    for spec in TENANTS:
        tenant_id = seed_id("tenant", spec.slug)
        data.add(TenantRow, id=tenant_id, slug=spec.slug, name=spec.name)

        for name, local_part, role, status in spec.users:
            data.add(
                UserRow,
                id=seed_id("user", local_part),
                tenant_id=tenant_id,
                email=f"{local_part}@{spec.slug}.example",
                name=name,
                role=role,
                status=status,
            )

        contract_id = seed_id("contract", spec.slug)
        data.add(
            ContractRow,
            id=contract_id,
            tenant_id=tenant_id,
            number=f"CT-{spec.slug.upper()}-001",
            status=ContractStatus.ACTIVE,
            starts_on=reference_date - timedelta(days=540),
        )
        for code, module_name, seats in spec.modules:
            data.add(
                ContractModuleRow,
                id=seed_id("module", f"{spec.slug}:{code}"),
                tenant_id=tenant_id,
                contract_id=contract_id,
                module_code=code,
                module_name=module_name,
                seats=seats,
            )

        # Uma fatura a cada 30 dias: as mais antigas pagas, as recentes em aberto.
        last = len(spec.invoice_numbers) - 1
        for position, number in enumerate(spec.invoice_numbers):
            due_date = reference_date + timedelta(days=30 * (position - last + 2))
            overdue_unpaid = rng.random() < 0.15
            paid = due_date < reference_date - timedelta(days=20) and not overdue_unpaid
            data.add(
                InvoiceRow,
                id=seed_id("invoice", f"{spec.slug}:{number}"),
                tenant_id=tenant_id,
                number=str(number),
                amount=Decimal(rng.randint(80_000, 900_000)) / 100,
                issued_on=due_date - timedelta(days=15),
                due_date=due_date,
                status=InvoiceStatus.PAID if paid else InvoiceStatus.OPEN,
            )

    _set_journey_invoices(data, reference_date)

    # Um crédito já concedido, para o saldo da fatura diferir do valor.
    data.add(
        CreditRow,
        id=seed_id("credit", "aurora:1049"),
        tenant_id=seed_id("tenant", "aurora"),
        invoice_id=seed_id("invoice", "aurora:1049"),
        amount=Decimal("150.00"),
        reason="Desconto comercial (seed)",
    )

    for name, local_part in OPERATORS:
        data.add(
            UserRow,
            id=seed_id("user", local_part),
            tenant_id=None,
            email=f"{local_part}@nexo.example",
            name=name,
            role=UserRole.SUPPORT_OPERATOR,
            status=UserStatus.ACTIVE,
        )
    return data


def _set_journey_invoices(data: SeedData, reference_date: date) -> None:
    """Fixa as faturas usadas nas jornadas, sem depender do sorteio."""
    overrides = {
        # J3: em aberto, abaixo de R$ 5.000, vencendo em 3 dias.
        seed_id("invoice", "aurora:1042"): {
            "amount": Decimal("3480.00"),
            "due_date": reference_date + timedelta(days=3),
            "status": InvoiceStatus.OPEN,
        },
        # Mesmo número em outro cliente, com dados diferentes.
        seed_id("invoice", "rota-norte:1042"): {
            "amount": Decimal("12950.00"),
            "due_date": reference_date - timedelta(days=45),
            "status": InvoiceStatus.PAID,
        },
    }
    for row in data.rows[InvoiceRow]:
        if row["id"] in overrides:
            row.update(overrides[row["id"]])
            row["issued_on"] = row["due_date"] - timedelta(days=15)


async def load_seed(session: AsyncSession, data: SeedData) -> None:
    """Apaga os dados de domínio e insere o seed, na transação da sessão."""
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    # TRUNCATE não aciona o gatilho de UPDATE/DELETE da auditoria.
    await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    for table in Base.metadata.sorted_tables:  # pais antes dos filhos
        model = next((m for m in data.rows if m.__table__ is table), None)
        if model is not None:
            await session.execute(insert(model), data.rows[model])


async def _main(reference_date: date) -> None:
    settings = get_settings()
    if settings.environment == "production":
        raise SystemExit("O seed apaga todos os dados e não roda em produção.")
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        async with create_sessions(engine).begin() as session:
            await load_seed(session, build_seed(reference_date))
    finally:
        await engine.dispose()
    print(f"Seed carregado com data de referência {reference_date.isoformat()}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Carrega os dados sintéticos da Nexo ERP.")
    parser.add_argument("--reference-date", type=date.fromisoformat, default=date.today())
    asyncio.run(_main(parser.parse_args().reference_date))
