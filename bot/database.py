from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


engine = None
SessionLocal = None


def init_engine(database_url: str):
    global engine, SessionLocal
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine
