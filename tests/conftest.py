import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, StaticPool
from sqlalchemy.orm import sessionmaker

from app import app, Base


@pytest.fixture(autouse=True)
def override_db():
    """Use an in-memory SQLite database for every test.
    StaticPool ensures all connections share the same in-memory DB."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    import app as app_module
    original = app_module.SessionLocal
    app_module.SessionLocal = TestSession
    yield TestSession
    app_module.SessionLocal = original
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def seeded_db(override_db):
    """Seed the test DB with a few scores."""
    from app import HighScore
    from datetime import datetime, timezone

    db = override_db()
    scores = [
        HighScore(name="Alice", score=1000, date=datetime(2024, 1, 1, tzinfo=timezone.utc)),
        HighScore(name="Alice", score=800, date=datetime(2024, 1, 2, tzinfo=timezone.utc)),
        HighScore(name="Bob", score=900, date=datetime(2024, 1, 1, tzinfo=timezone.utc)),
        HighScore(name="Charlie", score=700, date=datetime(2024, 1, 1, tzinfo=timezone.utc)),
    ]
    db.add_all(scores)
    db.commit()
    db.close()
