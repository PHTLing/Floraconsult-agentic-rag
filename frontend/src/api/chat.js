const rawBaseUrl = import.meta.env.VITE_API_BASE_URL;
const API_BASE_URL = (
    rawBaseUrl !== undefined && rawBaseUrl !== ""
        ? rawBaseUrl
        : import.meta.env.DEV
            ? "http://127.0.0.1:8000"
            : ""
).replace(/\/$/, "");

async function requestJson(path, options = {}) {
    const res = await fetch(`${API_BASE_URL}${path}`, {
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {}),
        },
    });

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
        throw new Error(data.detail || data.error || `Lỗi kết nối (${res.status})`);
    }
    return data;
}

export function searchFlowers(params = {}) {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.flower_type) query.set("flower_type", params.flower_type);
    if (params.arrangement_type) query.set("arrangement_type", params.arrangement_type);
    if (params.color) query.set("color", params.color);
    if (params.min_price !== undefined && params.min_price !== null) {
        query.set("min_price", String(params.min_price));
    }
    if (params.max_price !== undefined && params.max_price !== null) {
        query.set("max_price", String(params.max_price));
    }
    if (params.include_funeral) query.set("include_funeral", "true");
    query.set("limit", String(params.limit || 24));

    return requestJson(`/api/flowers/search?${query.toString()}`);
}

export function getFlowerDetail(flowerId) {
    return requestJson(`/api/flowers/${encodeURIComponent(flowerId)}`);
}

export function sendChatMessage({ sessionId, message = "", uiAction = null }) {
    return requestJson("/api/chat", {
        method: "POST",
        body: JSON.stringify({
            session_id: sessionId || "",
            message,
            ui_action: uiAction,
        }),
    });
}

export function getChatHistory(sessionId) {
    return requestJson(`/api/chat/history/${encodeURIComponent(sessionId)}`);
}

export function mockConfirmQrPayment(orderId, sessionId) {
    return requestJson(`/api/payments/mock-confirm/${encodeURIComponent(orderId)}`, {
        method: "POST",
        headers: { "X-Demo-Session": sessionId },
    });
}

export function trackOrders({ orderId = "", phone = "" }) {
    const query = new URLSearchParams();
    if (orderId) query.set("order_id", orderId.trim());
    if (phone) query.set("phone", phone.trim());
    return requestJson(`/api/orders/track?${query.toString()}`);
}