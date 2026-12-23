from app.modules.approvals.models import Approval


def make_approval(client, status="pending"):
    async def add():
        async with client.ctx.sessionmaker() as db:
            a = Approval(conversation_id=None, action="mail_send", account_email="me@x.com", status=status,
                         payload={"to": "b@x.com", "subject": "s", "body": "b"})
            db.add(a)
            await db.commit()
            return a.id
    return client.portal.call(add)


def test_reject_marks_request_and_cannot_be_decided_twice(client):
    aid = make_approval(client)
    r = client.post(f"/api/approvals/{aid}/reject")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert client.post(f"/api/approvals/{aid}/approve").status_code == 409


def test_unknown_approval_and_bad_decision(client):
    assert client.post("/api/approvals/999/approve").status_code == 404
    assert client.post(f"/api/approvals/{make_approval(client)}/maybe").status_code == 404


def test_approve_without_connected_mailbox_fails_safely(client):
    aid = make_approval(client)
    r = client.post(f"/api/approvals/{aid}/approve")
    assert r.json()["status"] == "failed" and "no longer connected" in r.json()["result"]


def test_list_filters_by_status(client):
    pending, done = make_approval(client), make_approval(client, "rejected")
    ids = lambda q: {a["id"] for a in client.get("/api/approvals" + q).json()}  # noqa: E731
    assert ids("?status=pending") == {pending} and ids("") == {pending, done}
