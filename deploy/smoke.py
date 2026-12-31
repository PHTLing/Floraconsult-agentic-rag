"""Run against a disposable Space build with no Groq key."""
import os
from uuid import uuid4

from fastapi.testclient import TestClient
from backend.api.main import app
from backend.core.config import settings


def smoke():
    assert settings.space_demo and settings.vietqr_mock_mode
    assert not os.getenv("GROQ_API_KEY")
    session = str(uuid4())
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/").status_code == 200
        for path in ("orders/track", "customers/0000000000", "inventory/low-stock", "staff/tickets"):
            assert client.get("/api/" + path).status_code == 404
        assert client.post("/api/payments/webhook").status_code in (404, 405)

        def chat(message, action=None):
            response = client.post("/api/chat", json={
                "session_id": session, "message": message, "ui_action": action,
            })
            response.raise_for_status()
            result = response.json()
            print(result["intent"], result["checkout_stage"], result["reply"][:100])
            return result

        items = client.get("/api/flowers/search", params={"q": "hoa hồng"}).json()["items"]
        item = next(f for f in items if f["in_stock"] and f["price"] > 0)
        assert client.get("/api/flowers/" + item["id"]).status_code == 200
        assert chat("Tìm bó hoa hồng tặng sinh nhật dưới 600k")["frontend_cards"]
        review = chat("Đặt 1 " + item["name"], {"action": "order_flower", "flower_id": item["id"]})
        assert review["checkout_stage"] == "REVIEWING", review["reply"]
        assert review["order_draft"]["phone"] == "0000000000"
        order = chat("Xác nhận")
        assert order["checkout_stage"] == "CONFIRMED", order["reply"]
        payment = order["payment_qr"]
        assert payment["qr_url"].startswith("data:image/svg+xml")
        path = "/api/payments/mock-confirm/" + payment["order_id"]
        assert client.post(path, headers={"X-Demo-Session": str(uuid4())}).status_code == 403
        assert client.post(path, headers={"X-Demo-Session": session}).status_code == 200
        assert client.get("/api/chat/history/" + session).json()["messages"]
        for _ in range(9):
            chat("Xin chào")
        assert client.post("/api/chat", json={"message": "Xin chào"}).status_code == 429
        print("Demo smoke checks passed")


if __name__ == "__main__":
    smoke()
