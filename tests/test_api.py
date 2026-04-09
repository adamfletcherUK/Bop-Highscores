import base64
import pytest


def _admin_headers():
    """Return HTTP Basic Auth headers for the admin user."""
    import os
    username = os.getenv("ADMIN_USERNAME", "admin")
    password = os.getenv("ADMIN_PASSWORD", "pinbot")
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


# ---------------------------------------------------------------------------
# GET / and GET /add — HTML pages
# ---------------------------------------------------------------------------

class TestHTMLPages:
    def test_index_returns_html(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]

    def test_add_page_returns_html(self, client):
        resp = client.get("/add")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]


# ---------------------------------------------------------------------------
# GET /api/scores
# ---------------------------------------------------------------------------

class TestGetScores:
    def test_empty_db_returns_empty_list(self, client):
        resp = client.get("/api/scores")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_returns_top_scores(self, client, seeded_db):
        resp = client.get("/api/scores")
        data = resp.json()
        assert len(data) <= 10
        # Scores should be descending
        scores = [s["score"] for s in data]
        assert scores == sorted(scores, reverse=True)

    def test_returns_highest_per_player(self, client, seeded_db):
        resp = client.get("/api/scores")
        data = resp.json()
        names = [s["name"] for s in data]
        # Alice has two scores; only highest should appear
        assert names.count("Alice") == 1
        alice = next(s for s in data if s["name"] == "Alice")
        assert alice["score"] == 1000

    def test_limit_of_10(self, client, override_db):
        """Even with >10 players, only 10 results returned."""
        from app import HighScore
        from datetime import datetime, timezone

        db = override_db()
        for i in range(15):
            db.add(HighScore(name=f"Player{i}", score=100 + i,
                             date=datetime(2024, 1, 1, tzinfo=timezone.utc)))
        db.commit()
        db.close()

        resp = client.get("/api/scores")
        assert len(resp.json()) == 10


# ---------------------------------------------------------------------------
# POST /api/scores
# ---------------------------------------------------------------------------

class TestPostScores:
    def test_valid_score(self, client):
        resp = client.post("/api/scores", json={"name": "TestPlayer", "score": 500})
        assert resp.status_code == 200
        assert resp.json()["message"] == "Score added successfully"
        # Verify it appears in the leaderboard
        scores = client.get("/api/scores").json()
        assert any(s["name"] == "TestPlayer" for s in scores)

    def test_profanity_rejected(self, client):
        resp = client.post("/api/scores", json={"name": "shit", "score": 100})
        assert resp.status_code == 422 or resp.status_code == 400

    def test_name_too_long_rejected(self, client):
        long_name = "A" * 21
        resp = client.post("/api/scores", json={"name": long_name, "score": 100})
        assert resp.status_code == 422

    def test_invalid_chars_rejected(self, client):
        resp = client.post("/api/scores", json={"name": "Player<script>", "score": 100})
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /api/player/{name}/scores
# ---------------------------------------------------------------------------

class TestPlayerScores:
    def test_returns_player_data(self, client, seeded_db):
        resp = client.get("/api/player/Alice/scores")
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Alice"
        assert len(data["scores"]) == 2
        assert "average_score" in data

    def test_404_for_unknown_player(self, client):
        resp = client.get("/api/player/Nobody/scores")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /api/admin/player/{name}
# ---------------------------------------------------------------------------

class TestAdminDelete:
    def test_requires_auth(self, client, seeded_db):
        resp = client.delete("/api/admin/player/Alice")
        assert resp.status_code == 401

    def test_deletes_player(self, client, seeded_db):
        resp = client.delete("/api/admin/player/Alice", headers=_admin_headers())
        assert resp.status_code == 200
        # Player should be gone
        resp2 = client.get("/api/player/Alice/scores")
        assert resp2.status_code == 404

    def test_404_for_unknown_player(self, client):
        resp = client.delete("/api/admin/player/Nobody", headers=_admin_headers())
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /qr
# ---------------------------------------------------------------------------

class TestQR:
    def test_returns_png(self, client):
        resp = client.get("/qr")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        # PNG magic bytes
        assert resp.content[:4] == b"\x89PNG"
