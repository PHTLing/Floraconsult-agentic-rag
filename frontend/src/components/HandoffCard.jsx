import React from "react";

const CATEGORY_LABEL = {
    COMPLAINT: "Ưu tiên xử lý khiếu nại",
    CUSTOM_DESIGN: "Tư vấn cắm hoa thiết kế riêng",
    HUMAN_AGENT: "Hỗ trợ trực tiếp từ nhân viên",
};

const STATUS_LABEL = {
    OPEN: "Đang chờ nhân viên tiếp nhận",
    IN_PROGRESS: "Nhân viên đang hỗ trợ",
    RESOLVED: "Đã hoàn tất hỗ trợ",
    CLOSED: "Đã đóng",
};

export default function HandoffCard({ ticket, onResumeAI }) {
    if (!ticket) return null;

    const staffMessages = (ticket.messages || []).filter((m) => m.sender_role === "STAFF");

    return (
        <div className="fc-handoff-card">
            <div className="fc-handoff-head">
                <span>🟠 {CATEGORY_LABEL[ticket.category] || "Hỗ trợ nhân viên"}</span>
                <span className="fc-handoff-badge">{ticket.ticket_id}</span>
            </div>

            <div style={{ marginTop: 4, fontSize: 11.5 }}>
                Trạng thái: <strong>{STATUS_LABEL[ticket.status] || ticket.status}</strong>
                {ticket.assigned_staff ? ` • Phụ trách: ${ticket.assigned_staff}` : ""}
            </div>

            {staffMessages.length > 0 && (
                <div className="fc-handoff-staff-list">
                    {staffMessages.map((msg) => (
                        <div key={msg.id} className="fc-handoff-staff-msg">
                            <div style={{ fontSize: 11, fontWeight: 700, color: "#15803d" }}>
                                👩‍💼 {msg.sender_name || "Nhân viên FloraConsult"}
                            </div>
                            <div style={{ marginTop: 2, whiteSpace: "pre-wrap" }}>{msg.content}</div>
                        </div>
                    ))}
                </div>
            )}

            {onResumeAI && (
                <div style={{ marginTop: 8, display: "flex", justifyContent: "flex-end" }}>
                    <button
                        type="button"
                        className="fc-btn fc-btn-outline"
                        style={{ padding: "4px 10px", fontSize: 11.5 }}
                        onClick={onResumeAI}
                    >
                        Quay lại trợ lý AI
                    </button>
                </div>
            )}
        </div>
    );
}