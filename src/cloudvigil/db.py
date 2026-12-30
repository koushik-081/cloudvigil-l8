from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from cloudvigil.config import get_settings
from cloudvigil.models import Base, Tenant


def build_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


def build_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    active = engine or build_engine()
    return sessionmaker(bind=active, autoflush=False, expire_on_commit=False)


def ensure_schema_and_seed(engine: Engine) -> None:
    """Create tables and idempotently seed demo tenants alpha & beta."""
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as db:
        if db.get(Tenant, "alpha") is None:
            db.add(
                Tenant(
                    tenant_id="alpha",
                    name="Swaraj FinTech Alpha",
                    max_vcpu=32,
                    used_vcpu=8,
                    monthly_budget_inr=120000,
                    spent_inr=30000,
                    allowed_regions=["mumbai", "pune"],
                    require_iso_for_prod=True,
                )
            )
        if db.get(Tenant, "beta") is None:
            db.add(
                Tenant(
                    tenant_id="beta",
                    name="Swaraj Retail Beta",
                    max_vcpu=16,
                    used_vcpu=4,
                    monthly_budget_inr=50000,
                    spent_inr=12000,
                    allowed_regions=["mumbai"],
                    require_iso_for_prod=False,
                )
            )
        db.commit()