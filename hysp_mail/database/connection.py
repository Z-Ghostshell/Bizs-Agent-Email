from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from hysp_mail.config.settings import get_settings

_engine = None
_session_maker = None


def _ensure_engine():
    global _engine, _session_maker
    if _engine is None:
        url = get_settings().DATABASE_URL
        _engine = create_engine(url)
        _session_maker = sessionmaker(autocommit=False, autoflush=False, bind=_engine)
    return _engine, _session_maker


class Base(DeclarativeBase):
    pass


def get_engine():
    eng, _ = _ensure_engine()
    return eng


def get_db() -> Generator[Session, None, None]:
    _, maker = _ensure_engine()
    db = maker()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def get_db_session() -> Generator[Session, None, None]:
    _, maker = _ensure_engine()
    db = maker()
    try:
        yield db
    finally:
        db.close()
