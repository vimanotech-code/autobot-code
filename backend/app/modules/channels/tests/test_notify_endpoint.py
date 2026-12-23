def test_notify_pending_approval_needs_a_running_channel(client, provider, mail=None):
    import asyncio as _a
    from app.modules.approvals.models import Approval

    async def add():
        async with client.ctx.sessionmaker() as db:
            a = Approval(conversation_id=1, action="mail_send", account_email="me@x.com", status="pending",
                         payload={"to": "b@x.com", "subject": "s", "body": "b"})
            db.add(a)
            await db.commit()
            return a.id
    aid = client.portal.call(add)
    r = client.post(f"/api/approvals/{aid}/notify")
    assert r.status_code == 409 and "No running channel" in r.json()["detail"]
    assert client.post("/api/approvals/999/notify").status_code == 404
