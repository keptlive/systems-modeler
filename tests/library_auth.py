"""The operator's credential for tests that change the server library."""
TOKEN = "test-only-library-write-token-000000000000"
AUTH = {"Authorization": "Bearer " + TOKEN}


def save(client, imported):
    """Store an imported model, which an import alone no longer does."""
    assert imported.status_code == 200, imported.text
    saved = client.post("/api/models", json=imported.json(), headers=AUTH)
    assert saved.status_code == 200, saved.text
    return saved
