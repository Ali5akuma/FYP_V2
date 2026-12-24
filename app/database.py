from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase

from app.config import settings

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30},  # wait for the other thread's write
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def prepare_tables() -> None:
    """Create missing tables, and add columns that a newer version gave to an existing table.

    Such a column needs a server_default, which also keeps the previous release working after a rollback.
    """
    Base.metadata.create_all(engine)
    for table in Base.metadata.sorted_tables:
        present = {column["name"] for column in inspect(engine).get_columns(table.name)}
        for column in table.columns:
            if column.name not in present and column.server_default is not None:
                kind = column.type.compile(engine.dialect)
                with engine.begin() as connection:
                    connection.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {kind} "
                                            f"NOT NULL DEFAULT '{column.server_default.arg}'"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
