def test_admin_token_required(client):
    assert client.get("/api/health").status_code == 200
    for path in ["/api/providers", "/api/conversations", "/api/channels", "/api/mail", "/api/approvals"]:
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401, path
        assert client.get(path, headers={"Authorization": ""}).status_code == 401, path
    assert client.get("/api/providers").status_code == 200
