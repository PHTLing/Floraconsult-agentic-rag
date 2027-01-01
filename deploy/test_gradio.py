"""Exercise a fresh, exported Gradio app without a Hub token, Groq or a GPU."""
import asyncio
import json
import os
from pathlib import Path
import re
import sys


async def check():
    import gradio as gr
    from gradio.state_holder import SessionState
    from app import demo
    from backend.db.sqlite import db_session
    from backend.db.vector import vector_store

    catalog = json.loads(Path("data/catalog.json").read_text(encoding="utf8"))
    assert set(catalog) == {"flowers", "flower_materials", "product_recipes"}
    assert vector_store.get_collection().count() == len(catalog["flowers"]) > 0
    with db_session() as db:
        for table in ("customers", "orders", "payments", "support_tickets"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0

    session = SessionState(demo)

    async def act(action, **kwargs):
        event = gr.EventData(None, {"action": action, **kwargs})
        result = await demo.process_api(0, [None], state=session, event_data=event)
        return result["data"][1]

    html = await act("message", text="Tìm bó hoa hồng tặng sinh nhật dưới 600k")
    ids = re.findall(r'data-action="detail" data-id="(.*?)"', html)
    assert len(ids) == 3
    assert "gần nhất với yêu cầu" in await act("rank")
    assert "Thành phần" in await act("detail", id=ids[0])
    assert "Xác nhận đặt thử" in await act("order", id=ids[0])
    assert "Thanh toán mô phỏng" in await act("message", text="Xác nhận")
    assert "Đã mô phỏng thanh toán" in await act("pay")
    assert "Hôm nay" in await act("new")
    assert "chọn lại" in await act("order", id=ids[0])
    html = await act("message", text="Tìm bó hoa hồng tặng mẹ", budget="500.000 ₫ – 1 triệu")
    prices = [int(s.replace(".", "")) for s in re.findall(r"<b>([\d.]+) ₫</b>", html)]
    assert prices and all(500000 <= price <= 1000000 for price in prices)
    print("PASS: clean data, search, semantic comparison, detail, mock payment, reset, budget")


if __name__ == "__main__":
    os.environ.pop("SPACE_ID", None)
    os.environ["GROQ_API_KEY"] = ""
    os.chdir(sys.argv[1])
    sys.path.insert(0, str(Path.cwd()))
    asyncio.run(check())
