"""FloraConsult's Gradio interface. Only trusted templates render as HTML."""
from html import escape
from pathlib import Path
from uuid import uuid4
import logging
import os
import re

import gradio as gr
from fastapi import HTTPException

from chat import BUDGETS, answer, fresh

ROOT = Path(__file__).parent
OCCASIONS = [
    ("Sinh nhật", "M3 19h18M4 19v-8h16v8M4 14q2 3 4 0t4 0t4 0t4 0M8 8V6m4 2V4m4 4V6"),
    ("Kỷ niệm", "M12 20 4 12C-2 5 7 1 12 7c5-6 14-2 8 5Z"),
    ("Tốt nghiệp", "M2 9 12 4 22 9 12 14ZM6 12v5q6 5 12 0v-5M22 9v7"),
    ("Khai trương", "M4 11v9h16v-9M2 10l3-6h14l3 6q-2 4-5 0-2 4-5 0-2 4-5 0-3 4-5 0M10 20v-5h4v5"),
]
STARTERS = [
    ("Tặng mẹ", "Hoa hồng dịu dàng", "Tìm bó hoa hồng tặng mẹ", "hoa-hong/13230_thanh-xuan"),
    ("Mừng tốt nghiệp", "Hướng dương rực rỡ", "Tìm hoa hướng dương mừng tốt nghiệp", "huong-duong/14474_mung-thanh-cong"),
    ("Kỷ niệm", "Sắc đỏ lãng mạn", "Tìm bó hoa hồng đỏ cho ngày kỷ niệm", "hoa-hong/8039_love-you-more"),
]


def icon(path):
    return (f'<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" '
            f'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round"><path d="{path}"/></svg>')


ARROW = icon("M5 19 19 5M6 5h13v13")
FLOWER = ('<svg viewBox="0 0 64 64" aria-hidden="true" class="blossom">'
          + "".join(f'<ellipse cx="32" cy="18" rx="8" ry="16" transform="rotate({a} 32 32)" '
                    'fill="currentColor" opacity=".83"/>' for a in range(0, 360, 45))
          + '<circle cx="32" cy="32" r="7" fill="var(--seed)"/></svg>')


def image(url):
    tag = ""
    if url.startswith("https://hoayeuthuong.com/"):
        tag = f'<img referrerpolicy="no-referrer" alt="" src="{escape(url)}">'
    return f'<span class="photo">{FLOWER}{tag}</span>'


def card_html(c):
    key = escape(str(c["id"]))
    price = f"{int(c['price']):,} ₫".replace(",", ".")
    return f"""<article>{image(c.get("image") or "")}
        <strong>{escape(c["name"])}</strong><b>{price}</b>
        <div><button data-action="detail" data-id="{key}">Chi tiết</button>
        <button class="accent" data-action="order" data-id="{key}">Đặt thử</button></div></article>"""


def intro():
    picks = "".join(f"""<button data-text="{text}">
        {image('https://hoayeuthuong.com/hinh-hoa-chinh/' + photo + '.jpg')}
        <span><b>{title}</b><small>{desc}</small></span>{ARROW}</button>"""
        for title, desc, text, photo in STARTERS)
    return f"""<div class="intro">
        <div class="mark">{FLOWER}</div>
        <h1>Hôm nay bạn muốn <em>tặng hoa cho ai?</em></h1>
        <p>Chọn một gợi ý hoặc kể mình nghe về người nhận và dịp tặng.</p>
        <div class="picks">{picks}</div></div>"""


def page(state):
    messages = "".join(state["history"]) or intro()
    controls = ""
    if state["review"]:
        controls = '<button data-text="Xác nhận">Xác nhận đặt thử</button><button data-text="Hủy đơn">Hủy đơn</button>'
    elif state["payment"]:
        controls = '<button data-action="pay">Thanh toán mô phỏng</button>'
    elif state["shortlist"]:
        controls = ('<button data-action="rank">Mẫu nào hợp nhất?</button>'
                    '<button data-text="Có mẫu nào rẻ hơn không?">Rẻ hơn</button>'
                    '<button data-text="Xem thêm mẫu khác">Xem thêm</button>')
    occasions = "".join(f'<button data-text="Tìm hoa {o.lower()}">{icon(path)}{o}</button>'
                        for o, path in OCCASIONS)
    prices = "".join(f'<label><input type="radio" name="budget" value="{title}" '
                     f'{"checked" if i==0 else ""}>{title}</label>'
                     for i, (title, _) in enumerate(BUDGETS))
    notice = ("Chỉ dùng dữ liệu giả. Nội dung chat có thể được gửi đến Groq."
              if os.getenv("GROQ_API_KEY") else "Chỉ dùng dữ liệu giả. Đơn hàng và thanh toán đều được mô phỏng.")
    return f"""<div class="flora" data-page="{uuid4().hex}">
        <button class="backdrop" data-toggle aria-label="Đóng bộ lọc"></button>
        <aside aria-label="Bộ lọc">
          <h2>{FLOWER}FloraConsult</h2>
          <button data-action="new" class="new">{icon('M5 12h14M12 5v14')}Trò chuyện mới</button>
          <h3>Dịp tặng hoa</h3>{occasions}
          <h3>Ngân sách</h3><div role="radiogroup" aria-label="Ngân sách">{prices}</div>
          <div class="foot">{icon('M12 22V10M12 17Q3 17 3 8q9 0 9 9M12 13Q12 3 21 3q0 10-9 10')}Tư vấn hoa bằng AI</div>
        </aside>
        <main><header>
          <button data-toggle aria-label="Mở bộ lọc">{icon('M3 6h18M3 12h18M3 18h18')}</button>
          <span>Trợ lý chọn hoa</span><i>Bản demo</i>
          <button data-action="new" aria-label="Trò chuyện mới">{icon('M5 12h14M12 5v14')}</button>
        </header>
        <div class="thread" aria-live="polite"><div class="feed">{messages}</div></div>
        <div class="bottom"><div class="controls">{controls}</div>
          <form><input maxlength="1000" aria-label="Tin nhắn"
              placeholder="Bạn muốn tìm hoa gì?" autocomplete="off">
          <button type="submit" aria-label="Gửi">{icon('M12 20V4M5 11l7-7 7 7')}</button></form>
          <small>{notice}</small></div></main></div>"""


def reply(text, cards=()):
    safe = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escape(text))
    safe = safe.removeprefix("### ")
    body = "".join(card_html(c) for c in cards)
    return f'<section><b>{FLOWER}FloraConsult</b><p>{safe}</p><div class="cards">{body}</div></section>'


async def respond(state, evt: gr.EventData):
    state = state or fresh()
    data = evt._data if isinstance(evt._data, dict) else {}
    if data.get("action") == "new":
        state = fresh()
        return state, page(state)
    try:
        user, message, cards = await answer(state, data)
        content = f'<div class="mine">{escape(user)}</div>' + reply(message, cards)
    except HTTPException as exc:
        content = reply(str(exc.detail))
    except ValueError:
        content = reply("Vui lòng chọn lại một mẫu hoặc bắt đầu cuộc trò chuyện mới.")
    except Exception as exc:
        logging.error("Chat turn failed: %s", type(exc).__name__)
        content = reply("Chưa thể xử lý yêu cầu. Bạn thử lại sau nhé.")
    state["history"] = (state["history"] + [content])[-12:]
    return state, page(state)


def interface():
    with gr.Blocks(title="FloraConsult") as demo:
        state = gr.State(None, time_to_live=3600)
        desk = gr.HTML(page(fresh()), js_on_load=(ROOT / "desk.js").read_text("utf8"),
                       css_template=(ROOT / "desk.css").read_text("utf8"), apply_default_css=False)
        desk.submit(respond, inputs=[state], outputs=[state, desk], show_progress="hidden",
                    concurrency_limit=1, api_visibility="private")
    return demo
