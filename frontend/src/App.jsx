import React, { useEffect, useMemo, useRef, useState } from "react";
import {
    getChatHistory,
    getFlowerDetail,
    mockConfirmQrPayment,
    searchFlowers,
    sendChatMessage,
    trackOrders,
} from "./api/chat";
import HandoffCard from "./components/HandoffCard";

const demo = import.meta.env.VITE_SPACE_DEMO === "true";
const SESSION_STORAGE_KEY = demo ? "flora_demo_session" : "floraconsult_session_id";

// Embedded Spaces may have browser storage disabled.
function saveSession(id) {
    try { (demo ? sessionStorage : localStorage).setItem(SESSION_STORAGE_KEY, id); } catch {}
}

const FLOWER_CATEGORIES = [
    { label: "Tất cả mẫu", value: "" },
    { label: "Hoa hồng", value: "hoa hồng" },
    { label: "Hướng dương", value: "hướng dương" },
    { label: "Tulip", value: "tulip" },
    { label: "Hoa lan", value: "hoa lan" },
    { label: "Cẩm tú cầu", value: "cẩm tú cầu" },
    { label: "Hoa baby", value: "hoa baby" },
];

const ARRANGEMENT_FILTERS = [
    { label: "Mọi kiểu dáng", value: "" },
    { label: "Bó hoa", value: "bouquet" },
    { label: "Giỏ / Lẵng", value: "basket" },
    { label: "Hộp hoa", value: "box" },
    { label: "Kệ chúc mừng", value: "stand" },
    { label: "Chậu / Bình", value: "pot" },
];

const PRICE_RANGES = [
    { label: "Mọi mức giá", min: null, max: null },
    { label: "Dưới 500k", min: null, max: 500000 },
    { label: "500k – 1 triệu", min: 500000, max: 1000000 },
    { label: "Trên 1 triệu", min: 1000000, max: null },
];

const STAGE_LABELS = {
    COLLECTING: { text: "Đang thu thập thông tin giao hàng", color: "#d97706", bg: "#fef3c7" },
    REVIEWING: { text: "Chờ bạn kiểm tra & xác nhận đơn", color: "#0284c7", bg: "#e0f2fe" },
    CONFIRMED: { text: "Đã lên đơn thành công", color: "#15803d", bg: "#dcfce7" },
};


function generateSessionId() {
    if (demo) return crypto.randomUUID();
    return `sess-${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36).slice(-4)}`;
}

function formatVnd(amount) {
    return `${Math.round(Number(amount || 0)).toLocaleString("vi-VN")} VNĐ`;
}

function getFlowerNamesOnly(detail) {
    if (Array.isArray(detail?.component_names) && detail.component_names.length > 0) {
        return detail.component_names.join(", ");
    }
    if (!detail?.components_text) return "Hoa tươi thiết kế theo mẫu";
    return detail.components_text
        .split(",")
        .map((item) => item.replace(/:\s*\d+.*$/, "").trim())
        .filter(Boolean)
        .join(", ");
}

/** Avatar nhân viên tư vấn hoa tươi (SVG sắc nét, luôn hiển thị ổn định) */
function ConsultantAvatar({ size = 44, showBadge = true }) {
    return (
        <div style={{ position: "relative", width: size, height: size, flexShrink: 0 }}>
            <svg
                width={size}
                height={size}
                viewBox="0 0 80 80"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
                style={{ borderRadius: "50%", boxShadow: "0 4px 12px rgba(27,67,50,0.18)" }}
            >
                <defs>
                    <linearGradient id="avatarBg" x1="0" y1="0" x2="80" y2="80" gradientUnits="userSpaceOnUse">
                        <stop offset="0%" stopColor="#fde68a" />
                        <stop offset="100%" stopColor="#fbcfe8" />
                    </linearGradient>
                </defs>
                <circle cx="40" cy="40" r="40" fill="url(#avatarBg)" />
                {/* Tóc sau */}
                <path d="M20 42C20 26 28 17 40 17C52 17 60 26 60 42V58H20V42Z" fill="#2d1e17" />
                {/* Áo đồng phục tiệm hoa */}
                <path d="M16 78C18 63 27 57 40 57C53 57 62 63 64 78H16Z" fill="#1b4332" />
                <path d="M33 57L40 67L47 57" fill="#ffffff" />
                {/* Cổ & Khuôn mặt */}
                <rect x="35" y="48" width="10" height="11" rx="5" fill="#fbd3b6" />
                <ellipse cx="40" cy="39" rx="14" ry="16" fill="#fde0c8" />
                {/* Má hồng & Nụ cười */}
                <circle cx="32" cy="42" r="2.6" fill="#f472b6" fillOpacity="0.45" />
                <circle cx="48" cy="42" r="2.6" fill="#f472b6" fillOpacity="0.45" />
                <path d="M35 45C37 47.5 43 47.5 45 45" stroke="#be123c" strokeWidth="2.2" strokeLinecap="round" />
                {/* Mắt */}
                <circle cx="34.5" cy="37" r="2" fill="#1e293b" />
                <circle cx="45.5" cy="37" r="2" fill="#1e293b" />
                {/* Tóc mái */}
                <path d="M26 36C27 25 34 21 43 22C50 23 54 28 54 36C49 30 43 28 36 30C31 31 28 34 26 36Z" fill="#2d1e17" />
                {/* Tai nghe tư vấn viên */}
                <path d="M24 37C24 26 31 19 40 19C49 19 56 26 56 37" stroke="#0f172a" strokeWidth="2.5" strokeLinecap="round" />
                <rect x="21" y="34" width="4.5" height="9" rx="2.2" fill="#0f172a" />
                <path d="M23 43C24 47 29 48 34 47.5" stroke="#0f172a" strokeWidth="1.8" strokeLinecap="round" />
                {/* Bông hoa nhỏ cài tóc */}
                <circle cx="53" cy="26" r="4.5" fill="#fb7185" />
                <circle cx="53" cy="26" r="1.8" fill="#fef08a" />
            </svg>
            {showBadge && (
                <span
                    title="Đang trực tuyến"
                    style={{
                        position: "absolute",
                        right: 1,
                        bottom: 1,
                        width: 12,
                        height: 12,
                        borderRadius: "50%",
                        backgroundColor: "#22c55e",
                        border: "2px solid #ffffff",
                    }}
                />
            )}
        </div>
    );
}

/** Hiển thị văn bản có định dạng cơ bản (**bold**, `code`, danh sách) */
function FormattedMessage({ text }) {
    const lines = String(text || "").split("\n");

    const renderInline = (line) => {
        const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
        return parts.map((part, idx) => {
            if (part.startsWith("**") && part.endsWith("**")) {
                return <strong key={idx}>{part.slice(2, -2)}</strong>;
            }
            if (part.startsWith("`") && part.endsWith("`")) {
                return (
                    <code key={idx} className="fc-inline-code">
                        {part.slice(1, -1)}
                    </code>
                );
            }
            return <React.Fragment key={idx}>{part}</React.Fragment>;
        });
    };

    return (
        <div className="fc-msg-text">
            {lines.map((line, i) => {
                const trimmed = line.trim();
                if (!trimmed) return <div key={i} style={{ height: 6 }} />;
                if (trimmed.startsWith("### ")) {
                    return (
                        <div key={i} className="fc-msg-h3">
                            {renderInline(trimmed.slice(4))}
                        </div>
                    );
                }
                if (trimmed.startsWith("- ")) {
                    return (
                        <div key={i} className="fc-msg-bullet">
                            <span>•</span>
                            <div>{renderInline(trimmed.slice(2))}</div>
                        </div>
                    );
                }
                return <div key={i}>{renderInline(line)}</div>;
            })}
        </div>
    );
}

/** Cửa sổ xem ảnh toàn màn hình hỗ trợ phóng to, thu nhỏ và kéo thả vùng xem */
function ImageLightbox({ image, onClose }) {
    const [scale, setScale] = useState(1);
    const [position, setPosition] = useState({ x: 0, y: 0 });
    const [isDragging, setIsDragging] = useState(false);
    const dragOriginRef = useRef({ x: 0, y: 0 });

    useEffect(() => {
        if (!image) return;
        setScale(1);
        setPosition({ x: 0, y: 0 });
        setIsDragging(false);

        const prevOverflow = document.body.style.overflow;
        document.body.style.overflow = "hidden";

        const handleKeyDown = (e) => {
            if (e.key === "Escape") onClose();
            else if (e.key === "+" || e.key === "=") {
                setScale((s) => Math.min(4.5, Number((s + 0.35).toFixed(2))));
            } else if (e.key === "-") {
                setScale((s) => {
                    const next = Math.max(1, Number((s - 0.35).toFixed(2)));
                    if (next <= 1) setPosition({ x: 0, y: 0 });
                    return next;
                });
            } else if (e.key === "0") {
                setScale(1);
                setPosition({ x: 0, y: 0 });
            }
        };

        window.addEventListener("keydown", handleKeyDown);
        return () => {
            document.body.style.overflow = prevOverflow;
            window.removeEventListener("keydown", handleKeyDown);
        };
    }, [image, onClose]);

    if (!image) return null;

    const zoomIn = () => setScale((s) => Math.min(4.5, Number((s + 0.35).toFixed(2))));

    const zoomOut = () => {
        setScale((s) => {
            const next = Math.max(1, Number((s - 0.35).toFixed(2)));
            if (next <= 1) setPosition({ x: 0, y: 0 });
            return next;
        });
    };

    const resetView = () => {
        setScale(1);
        setPosition({ x: 0, y: 0 });
    };

    const handleWheel = (e) => {
        e.preventDefault();
        const delta = e.deltaY < 0 ? 0.25 : -0.25;
        setScale((s) => {
            const next = Math.min(4.5, Math.max(1, Number((s + delta).toFixed(2))));
            if (next <= 1) setPosition({ x: 0, y: 0 });
            return next;
        });
    };

    const handleDoubleClick = () => {
        if (scale > 1.1) {
            resetView();
        } else {
            setScale(2.2);
        }
    };

    const handlePointerDown = (e) => {
        if (scale <= 1) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        setIsDragging(true);
        dragOriginRef.current = {
            x: e.clientX - position.x,
            y: e.clientY - position.y,
        };
    };

    const handlePointerMove = (e) => {
        if (!isDragging) return;
        setPosition({
            x: e.clientX - dragOriginRef.current.x,
            y: e.clientY - dragOriginRef.current.y,
        });
    };

    const handlePointerUp = (e) => {
        if (!isDragging) return;
        setIsDragging(false);
        try {
            e.currentTarget.releasePointerCapture(e.pointerId);
        } catch {
            // Bỏ qua nếu pointer đã được giải phóng
        }
    };

    return (
        <div className="fc-lightbox-backdrop" onClick={onClose} role="dialog" aria-modal="true">
            {/* Thanh công cụ phía trên */}
            <div className="fc-lightbox-toolbar" onClick={(e) => e.stopPropagation()}>
                <div className="fc-lightbox-title">
                    <strong>{image.alt || "Ảnh mẫu hoa"}</strong>
                    {image.subtitle && <span> • {image.subtitle}</span>}
                </div>
                <div className="fc-lightbox-controls">
                    <button
                        type="button"
                        className="fc-lb-btn"
                        onClick={zoomOut}
                        disabled={scale <= 1}
                        title="Thu nhỏ (-)"
                    >
                        −
                    </button>
                    <button
                        type="button"
                        className="fc-lb-btn fc-lb-percent"
                        onClick={resetView}
                        title="Đặt lại kích thước gốc (0)"
                    >
                        {Math.round(scale * 100)}%
                    </button>
                    <button
                        type="button"
                        className="fc-lb-btn"
                        onClick={zoomIn}
                        disabled={scale >= 4.5}
                        title="Phóng to (+)"
                    >
                        +
                    </button>
                    <button
                        type="button"
                        className="fc-lb-btn fc-lb-close"
                        onClick={onClose}
                        title="Đóng (ESC)"
                    >
                        ✕
                    </button>
                </div>
            </div>

            {/* Khu vực hiển thị & kéo thả ảnh */}
            <div
                className="fc-lightbox-stage"
                onWheel={handleWheel}
                onClick={(e) => e.stopPropagation()}
                onPointerDown={handlePointerDown}
                onPointerMove={handlePointerMove}
                onPointerUp={handlePointerUp}
                onPointerCancel={handlePointerUp}
                onDoubleClick={handleDoubleClick}
                style={{
                    cursor: scale > 1 ? (isDragging ? "grabbing" : "grab") : "zoom-in",
                }}
            >
                <img
                    src={image.src}
                    alt={image.alt || "Ảnh mẫu hoa"}
                    draggable={false}
                    className="fc-lightbox-img"
                    style={{
                        transform: `translate3d(${position.x}px, ${position.y}px, 0) scale(${scale})`,
                        transition: isDragging ? "none" : "transform 0.16s ease-out",
                    }}
                />
            </div>

            <div className="fc-lightbox-hint" onClick={(e) => e.stopPropagation()}>
                Cuộn chuột hoặc nhấp đúp để phóng to • Kéo ảnh để di chuyển vùng xem • Nhấn ESC để đóng
            </div>
        </div>
    );
}

export default function App() {
    // === CATALOG STATE ===
    const [flowers, setFlowers] = useState([]);
    const [loadingCatalog, setLoadingCatalog] = useState(true);
    const [catalogError, setCatalogError] = useState("");
    const [searchInput, setSearchInput] = useState("");
    const [selectedType, setSelectedType] = useState("");
    const [selectedArrangement, setSelectedArrangement] = useState("");
    const [selectedPriceIdx, setSelectedPriceIdx] = useState(0);
    const [lightboxImage, setLightboxImage] = useState(null);

    // === DETAIL MODAL & ORDER TRACKER MODAL ===
    const [detailModalData, setDetailModalData] = useState(null);
    const [loadingDetail, setLoadingDetail] = useState(false);
    const [showTrackModal, setShowTrackModal] = useState(false);
    const [trackQuery, setTrackQuery] = useState("");
    const [trackedOrders, setTrackedOrders] = useState([]);
    const [trackingLoading, setTrackingLoading] = useState(false);

    // === CHAT AGENT STATE ===
    const [sessionId, setSessionId] = useState(() => {
        let saved;
        try { saved = (demo ? sessionStorage : localStorage).getItem(SESSION_STORAGE_KEY); } catch {}
        if (saved) return saved;
        const fresh = generateSessionId();
        saveSession(fresh);
        return fresh;
    });
    const [chatOpen, setChatOpen] = useState(false);
    const [showGreetingBubble, setShowGreetingBubble] = useState(true);
    const [messages, setMessages] = useState([]);
    const [chatInput, setChatInput] = useState("");
    const [sendingChat, setSendingChat] = useState(false);
    const [checkoutStage, setCheckoutStage] = useState("IDLE");
    const [confirmingQrId, setConfirmingQrId] = useState("");
    const [handoffTicket, setHandoffTicket] = useState(null);

    const chatEndRef = useRef(null);

    // Tải danh sách hoa cho trang chủ
    useEffect(() => {
        let cancelled = false;
        async function loadCatalog() {
            setLoadingCatalog(true);
            setCatalogError("");
            try {
                const priceCfg = PRICE_RANGES[selectedPriceIdx] || PRICE_RANGES[0];
                const data = await searchFlowers({
                    q: searchInput.trim() || "hoa tươi",
                    flower_type: selectedType || undefined,
                    arrangement_type: selectedArrangement || undefined,
                    min_price: priceCfg.min,
                    max_price: priceCfg.max,
                    limit: 24,
                });
                if (!cancelled) {
                    setFlowers(data.items || []);
                }
            } catch (err) {
                if (!cancelled) {
                    setCatalogError(err.message || "Không tải được danh sách hoa.");
                }
            } finally {
                if (!cancelled) setLoadingCatalog(false);
            }
        }

        const timer = setTimeout(loadCatalog, 220);
        return () => {
            cancelled = true;
            clearTimeout(timer);
        };
    }, [searchInput, selectedType, selectedArrangement, selectedPriceIdx]);

    // Khôi phục lịch sử chat theo session_id
    useEffect(() => {
        let cancelled = false;
        async function restoreHistory() {
            try {
                const hist = await getChatHistory(sessionId);
                if (cancelled) return;
                if (hist.messages && hist.messages.length > 0) {
                    const restored = hist.messages.map((m, idx) => ({
                        id: `hist-${idx}`,
                        role: m.role,
                        content: m.content,
                        cards: [],
                        paymentQr: idx === hist.messages.length - 1 ? hist.payment_qr : null,
                    }));
                    setMessages(restored);
                    setCheckoutStage(hist.checkout_stage || "IDLE");
                    setHandoffTicket(hist.handoff_active ? hist.handoff_ticket || null : null);
                } else {
                    setMessages([
                        {
                            id: "welcome-msg",
                            role: "assistant",
                            content:
                                "Chào anh/chị 🌷 Em là **Hoa Hoa**, tư vấn viên của **FloraConsult**.\nAnh/chị đang tìm hoa cho dịp nào hay muốn đặt mẫu nào trên trang chủ để em hỗ trợ ngay nhé?",
                            cards: [],
                            paymentQr: null,
                        },
                    ]);
                    setCheckoutStage("IDLE");
                    setHandoffTicket(null);
                }
            } catch {
                setHandoffTicket(null);
                setMessages([
                    {
                        id: "welcome-msg",
                        role: "assistant",
                        content:
                            "Chào anh/chị 🌷 Em là **Hoa Hoa**, tư vấn viên của **FloraConsult**.\nAnh/chị cần tìm hoa theo ngân sách, dịp tặng hay đặt giao hỏa tốc cứ nhắn em nhé!",
                        cards: [],
                        paymentQr: null,
                    },
                ]);
            }
        }
        restoreHistory();
        return () => {
            cancelled = true;
        };
    }, [sessionId]);

    useEffect(() => {
        if (chatOpen) {
            chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
        }
    }, [messages, chatOpen, sendingChat]);

    // Polling cập nhật phản hồi từ nhân viên khi ticket đang OPEN hoặc IN_PROGRESS
    useEffect(() => {
        if (!handoffTicket || !["OPEN", "IN_PROGRESS"].includes(handoffTicket.status)) {
            return;
        }

        let cancelled = false;
        const intervalId = setInterval(async () => {
            try {
                const resp = await fetch(`/api/tickets/session/${encodeURIComponent(sessionId)}`);
                if (!resp.ok) return;
                const data = await resp.json();
                if (cancelled) return;

                if (!data.active || !data.ticket) {
                    setHandoffTicket(null);
                } else {
                    setHandoffTicket(data.ticket);
                }
            } catch {
                // Bỏ qua lỗi mạng tạm thời giữa các lần polling
            }
        }, 4000);

        return () => {
            cancelled = true;
            clearInterval(intervalId);
        };
    }, [handoffTicket?.ticket_id, handoffTicket?.status, sessionId]);

    const quickSuggestions = useMemo(() => {
        if (handoffTicket && ["OPEN", "IN_PROGRESS"].includes(handoffTicket.status)) {
            return ["Quay lại trợ lý AI", "Số điện thoại của mình là "];
        }
        if (checkoutStage === "REVIEWING") {
            return demo ? ["Xác nhận", "Hủy đơn"] : ["Xác nhận", "Giao hỏa tốc", "Thanh toán COD", "Hủy đơn"];
        }
        if (checkoutStage === "COLLECTING") {
            return demo ? ["Hủy đơn"] : ["Giao hôm nay lúc 17h", "Thanh toán VietQR", "Hủy đơn"];
        }
        return [
            "Hoa sinh nhật dưới 500k",
            "Bó hoa hồng đỏ lãng mạn",
            "Kệ hoa khai trương sang trọng",
            demo ? "Có mẫu nào rẻ hơn không?" : "Phí ship tính thế nào?",
        ];
    }, [checkoutStage, handoffTicket]);

    async function handleSendMessage(customText = null, uiAction = null) {
        const text = (customText !== null ? customText : chatInput).trim();
        if (!text && !uiAction) return;
        if (sendingChat) return;

        setChatOpen(true);
        setShowGreetingBubble(false);

        const displayUserText =
            text ||
            (uiAction?.action === "view_detail"
                ? `Xem chi tiết mẫu #${uiAction.flower_id}`
                : `Đặt ${uiAction?.quantity || 1} mẫu #${uiAction?.flower_id}`);

        const userMsg = {
            id: `u-${Date.now()}`,
            role: "user",
            content: displayUserText,
        };
        setMessages((prev) => [...prev, userMsg]);
        if (customText === null) setChatInput("");
        setSendingChat(true);

        try {
            const res = await sendChatMessage({
                sessionId,
                message: text,
                uiAction,
            });

            if (res.session_id && res.session_id !== sessionId) {
                setSessionId(res.session_id);
                saveSession(res.session_id);
            }

            setCheckoutStage(res.checkout_stage || "IDLE");
            setHandoffTicket(res.handoff_active ? res.handoff_ticket || null : null);
            setMessages((prev) => [
                ...prev,
                {
                    id: `a-${Date.now()}`,
                    role: "assistant",
                    content: res.reply,
                    cards: res.frontend_cards || [],
                    paymentQr: res.payment_qr || null,
                },
            ]);
        } catch (err) {
            setMessages((prev) => [
                ...prev,
                {
                    id: `err-${Date.now()}`,
                    role: "assistant",
                    content: `⚠️ Xin lỗi anh/chị, kết nối tạm gián đoạn: ${err.message}`,
                    cards: [],
                    paymentQr: null,
                },
            ]);
        } finally {
            setSendingChat(false);
        }
    }

    async function handleOpenDetailModal(flowerId) {
        setLoadingDetail(true);
        try {
            const detail = await getFlowerDetail(flowerId);
            setDetailModalData(detail);
        } catch (err) {
            alert(err.message || "Không tải được chi tiết mẫu hoa.");
        } finally {
            setLoadingDetail(false);
        }
    }

    function handleQuickOrderFromCard(flower) {
        setDetailModalData(null);
        handleSendMessage(`Đặt 1 ${flower.name}`, {
            action: "order_flower",
            flower_id: String(flower.id),
            quantity: 1,
        });
    }

    async function handleMockQrConfirm(orderId) {
        if (!orderId || confirmingQrId) return;
        setConfirmingQrId(orderId);
        try {
            await mockConfirmQrPayment(orderId, sessionId);
            setMessages((prev) =>
                prev.map((m) =>
                    m.paymentQr?.order_id === orderId
                        ? { ...m, paymentQr: { ...m.paymentQr, status: "PAID" } }
                        : m
                )
            );
            setMessages((prev) => [
                ...prev,
                {
                    id: `paid-${Date.now()}`,
                    role: "assistant",
                    content: demo ? "✅ Đã mô phỏng thanh toán. Không có giao dịch hay giao hàng thật." : `✅ Hệ thống đã nhận thanh toán cho đơn **\`${orderId}\`**! Nguyên liệu hoa tươi đã được xuất kho để nghệ nhân cắm hoa và giao đúng hẹn cho anh/chị ạ 🌷`,
                    cards: [],
                    paymentQr: null,
                },
            ]);
        } catch (err) {
            alert(err.message || "Không thể xác nhận thanh toán ảo.");
        } finally {
            setConfirmingQrId("");
        }
    }

    function handleResetConversation() {
        const fresh = generateSessionId();
        saveSession(fresh);
        setHandoffTicket(null);
        setSessionId(fresh);
    }

    async function handleTrackOrderSubmit(e) {
        e.preventDefault();
        if (!trackQuery.trim()) return;
        setTrackingLoading(true);
        try {
            const q = trackQuery.trim();
            const isOrderId = /^flora-/i.test(q);
            const res = await trackOrders(isOrderId ? { orderId: q } : { phone: q });
            setTrackedOrders(res.orders || []);
        } catch (err) {
            alert(err.message);
        } finally {
            setTrackingLoading(false);
        }
    }

    const stageBadge = STAGE_LABELS[checkoutStage];

    return (
        <div className="fc-app">
            <style>{`
        :root {
          --bg-page: #faf8f5;
          --bg-card: #ffffff;
          --primary: #1b4332;
          --primary-hover: #2d6a4f;
          --accent: #e11d48;
          --accent-soft: #fff1f2;
          --text-main: #1e293b;
          --text-muted: #64748b;
          --border: #e2e8f0;
          --shadow-sm: 0 2px 8px rgba(15, 23, 42, 0.05);
          --shadow-md: 0 10px 28px rgba(15, 23, 42, 0.08);
          --shadow-lg: 0 20px 45px rgba(15, 23, 42, 0.16);
        }
        * { box-sizing: border-box; }
        body {
          margin: 0;
          font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
          background: var(--bg-page);
          color: var(--text-main);
        }
        .fc-header {
          position: sticky; top: 0; z-index: 30;
          background: rgba(255,255,255,0.92);
          backdrop-filter: blur(12px);
          border-bottom: 1px solid var(--border);
        }
        .fc-header-inner {
          max-width: 1240px; margin: 0 auto; padding: 14px 20px;
          display: flex; align-items: center; justify-content: space-between; gap: 16px;
        }
        .fc-brand { display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 20px; color: var(--primary); }
        .fc-brand-sub { font-size: 12px; font-weight: 500; color: var(--text-muted); }
        .fc-nav-actions { display: flex; align-items: center; gap: 10px; }
        .fc-btn {
          border: none; border-radius: 10px; padding: 9px 15px; font-size: 13.5px;
          font-weight: 600; cursor: pointer; transition: all 0.18s ease;
          display: inline-flex; align-items: center; justify-content: center; gap: 6px;
        }
        .fc-btn-primary { background: var(--primary); color: #fff; }
        .fc-btn-primary:hover { background: var(--primary-hover); transform: translateY(-1px); }
        .fc-btn-outline { background: #fff; color: var(--text-main); border: 1px solid var(--border); }
        .fc-btn-outline:hover { border-color: var(--primary); color: var(--primary); }
        .fc-btn-accent { background: var(--accent); color: #fff; }
        .fc-btn-accent:hover { background: #be123c; }

        .fc-hero {
          background: linear-gradient(125deg, #1b4332 0%, #2d6a4f 55%, #40916c 100%);
          color: #fff; padding: 38px 20px;
        }
        .fc-hero-inner {
          max-width: 1240px; margin: 0 auto;
          display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 24px;
        }
        .fc-hero h1 { margin: 0 0 10px; font-size: 30px; line-height: 1.25; }
        .fc-hero p { margin: 0; opacity: 0.92; font-size: 15px; max-width: 580px; line-height: 1.55; }
        .fc-hero-badges { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }
        .fc-hero-badge {
          background: rgba(255,255,255,0.14); padding: 6px 12px; border-radius: 999px;
          font-size: 12.5px; font-weight: 500;
        }

        .fc-main { max-width: 1240px; margin: 0 auto; padding: 24px 20px 100px; }
        .fc-filter-box {
          background: #fff; border: 1px solid var(--border); border-radius: 16px;
          padding: 18px; box-shadow: var(--shadow-sm); margin-bottom: 24px;
        }
        .fc-search-row { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 14px; }
        .fc-search-input {
          flex: 1; min-width: 240px; padding: 11px 16px; border-radius: 12px;
          border: 1px solid var(--border); font-size: 14px; outline: none;
        }
        .fc-search-input:focus { border-color: var(--primary); box-shadow: 0 0 0 3px rgba(27,67,50,0.1); }
        .fc-select {
          padding: 10px 14px; border-radius: 12px; border: 1px solid var(--border);
          background: #fff; font-size: 13.5px; color: var(--text-main); cursor: pointer;
        }
        .fc-pills { display: flex; flex-wrap: wrap; gap: 8px; }
        .fc-pill {
          padding: 7px 14px; border-radius: 999px; border: 1px solid var(--border);
          background: #f8fafc; font-size: 13px; font-weight: 500; cursor: pointer;
          transition: all 0.15s;
        }
        .fc-pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }

        .fc-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(265px, 1fr));
          gap: 20px;
        }
        .fc-card {
          background: var(--bg-card); border: 1px solid var(--border); border-radius: 16px;
          overflow: hidden; box-shadow: var(--shadow-sm); display: flex; flex-direction: column;
          transition: transform 0.2s ease, box-shadow 0.2s ease;
        }
        .fc-card:hover { transform: translateY(-4px); box-shadow: var(--shadow-md); }
        .fc-card-img-wrap { position: relative; height: 220px; background: #f1f5f9; overflow: hidden; }
        .fc-card-img { width: 100%; height: 100%; object-fit: cover; }
        .fc-stock-tag {
          position: absolute; top: 10px; left: 10px; padding: 4px 10px; border-radius: 999px;
          font-size: 11.5px; font-weight: 700;
        }
        .fc-detail-section-label {
            font-size: 12.5px;
            font-weight: 700;
            color: var(--text-muted);
            text-transform: uppercase;
            letter-spacing: 0.03em;
            margin-bottom: 5px;
        }
        .fc-desc-scrollbox {
            max-height: 125px;
            overflow-y: auto;
            background: #f8fafc;
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 10px 12px;
            font-size: 13.5px;
            color: var(--text-main);
            line-height: 1.55;
            white-space: pre-line;
            scrollbar-width: thin;
            scrollbar-color: #cbd5e1 transparent;
        }
        .fc-desc-scrollbox::-webkit-scrollbar {
            width: 6px;
        }
        .fc-desc-scrollbox::-webkit-scrollbar-thumb {
            background-color: #cbd5e1;
            border-radius: 999px;
        }
        .fc-tag-list {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
        }
        .fc-tag-chip {
            background: #ecfdf5;
            color: #1b4332;
            border: 1px solid #a7f3d0;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
        }
        .fc-stock-in { background: #dcfce7; color: #166534; }
        .fc-stock-out { background: #fef3c7; color: #92400e; }
        .fc-prep-tag {
          position: absolute; bottom: 10px; right: 10px; background: rgba(15,23,42,0.72);
          color: #fff; padding: 3px 9px; border-radius: 8px; font-size: 11px;
        }
        .fc-card-body { padding: 15px; flex: 1; display: flex; flex-direction: column; }
        .fc-card-title { margin: 0 0 6px; font-size: 16px; font-weight: 700; color: var(--text-main); }
        .fc-card-desc {
          font-size: 13px; color: var(--text-muted); line-height: 1.45; margin: 0 0 12px;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
        }
        .fc-price-row { margin-top: auto; display: flex; align-items: baseline; gap: 8px; margin-bottom: 12px; }
        .fc-price { font-size: 17px; font-weight: 800; color: var(--accent); }
        .fc-old-price { font-size: 12.5px; color: #94a3b8; text-decoration: line-through; }
        .fc-card-actions { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }

        /* === FLOATING CONSULTANT WIDGET === */
        .fc-widget-launcher {
          position: fixed; right: 24px; bottom: 24px; z-index: 50;
          display: flex; align-items: flex-end; gap: 12px;
        }
        .fc-greeting-bubble {
          background: #fff; border: 1px solid var(--border); border-radius: 16px 16px 4px 16px;
          padding: 12px 15px; max-width: 255px; box-shadow: var(--shadow-md);
          font-size: 13px; line-height: 1.45; color: var(--text-main); cursor: pointer;
          position: relative; animation: fcFadeUp 0.3s ease;
        }
        .fc-greeting-close {
          position: absolute; top: 6px; right: 8px; border: none; background: transparent;
          color: #94a3b8; cursor: pointer; font-size: 14px;
        }
        .fc-avatar-btn {
          border: 3px solid #fff; background: #fff; border-radius: 50%; padding: 0;
          cursor: pointer; box-shadow: var(--shadow-lg); transition: transform 0.2s;
        }
        .fc-avatar-btn:hover { transform: scale(1.06); }

        .fc-chat-window {
          position: fixed; right: 24px; bottom: 24px; z-index: 60;
          width: 410px; max-width: calc(100vw - 24px); height: 610px; max-height: calc(100vh - 48px);
          background: #fff; border-radius: 20px; border: 1px solid var(--border);
          box-shadow: var(--shadow-lg); display: flex; flex-direction: column; overflow: hidden;
          animation: fcFadeUp 0.22s ease;
        }
        .fc-chat-header {
          background: var(--primary); color: #fff; padding: 13px 16px;
          display: flex; align-items: center; justify-content: space-between; gap: 10px;
        }
        .fc-chat-header-info { display: flex; align-items: center; gap: 10px; }
        .fc-chat-messages {
          flex: 1; overflow-y: auto; padding: 14px; background: #f8fafc;
          display: flex; flex-direction: column; gap: 12px;
        }
        .fc-bubble-row { display: flex; gap: 8px; align-items: flex-end; }
        .fc-bubble-row.user { justify-content: flex-end; }
        .fc-bubble {
          max-width: 82%; padding: 10px 13px; border-radius: 16px; font-size: 13.5px; line-height: 1.5;
          word-break: break-word;
        }
        .fc-bubble.assistant {
          background: #fff; color: var(--text-main); border: 1px solid var(--border);
          border-bottom-left-radius: 4px; box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        }
        .fc-bubble.user {
          background: var(--primary); color: #fff; border-bottom-right-radius: 4px;
        }
        .fc-inline-code {
          background: #f1f5f9; color: #0f172a; padding: 1px 5px; border-radius: 5px;
          font-family: monospace; font-size: 12px;
        }
        .fc-msg-h3 { font-weight: 700; font-size: 14.5px; margin-bottom: 4px; color: var(--primary); }
        .fc-msg-bullet { display: flex; gap: 6px; margin: 2px 0; }

        .fc-mini-cards { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
        .fc-mini-card {
          display: flex; gap: 10px; background: #fff; border: 1px solid var(--border);
          border-radius: 12px; padding: 8px; align-items: center;
        }
        .fc-mini-card img { width: 56px; height: 56px; border-radius: 8px; object-fit: cover; background: #f1f5f9; }
        .fc-qr-box {
          margin-top: 10px; background: #fff; border: 1px solid #fecdd3; border-radius: 14px;
          padding: 12px; text-align: center;
        }
        .fc-qr-box img { width: 210px; max-width: 100%; border-radius: 10px; }

        .fc-chips {
          padding: 8px 12px; display: flex; gap: 6px; overflow-x: auto;
          background: #fff; border-top: 1px solid #f1f5f9;
        }
        .fc-chip {
          white-space: nowrap; font-size: 12px; padding: 5px 11px; border-radius: 999px;
          border: 1px solid var(--border); background: #f8fafc; cursor: pointer;
        }
        .fc-chip:hover { border-color: var(--primary); color: var(--primary); }
        .fc-chat-input-bar {
          padding: 10px 12px; background: #fff; border-top: 1px solid var(--border);
          display: flex; gap: 8px;
        }
        .fc-chat-input {
          flex: 1; border: 1px solid var(--border); border-radius: 12px; padding: 9px 12px;
          font-size: 13.5px; outline: none;
        }
        .fc-chat-input:focus { border-color: var(--primary); }

        .fc-modal-backdrop {
          position: fixed; inset: 0; background: rgba(15,23,42,0.52); z-index: 80;
          display: flex; align-items: center; justify-content: center; padding: 16px;
        }
        .fc-modal {
          background: #fff; border-radius: 20px; max-width: 620px; width: 100%;
          max-height: 90vh; overflow-y: auto; padding: 22px; box-shadow: var(--shadow-lg);
        }

        /* === ZOOMABLE CHAT CARD IMAGE & FULLSCREEN LIGHTBOX === */
        .fc-mini-img-wrap {
          position: relative;
          width: 64px;
          height: 64px;
          flex-shrink: 0;
          border-radius: 9px;
          overflow: hidden;
          cursor: zoom-in;
          background: #f1f5f9;
        }
        .fc-mini-img-wrap img {
          width: 100%;
          height: 100%;
          object-fit: cover;
          display: block;
          transition: transform 0.2s ease;
        }
        .fc-mini-img-wrap:hover img {
          transform: scale(1.08);
        }
        .fc-mini-zoom-badge {
          position: absolute;
          right: 3px;
          bottom: 3px;
          width: 20px;
          height: 20px;
          border-radius: 50%;
          background: rgba(15, 23, 42, 0.7);
          color: #fff;
          font-size: 11px;
          display: flex;
          align-items: center;
          justify-content: center;
          pointer-events: none;
        }

        .fc-lightbox-backdrop {
          position: fixed;
          inset: 0;
          z-index: 120;
          background: rgba(15, 23, 42, 0.9);
          backdrop-filter: blur(6px);
          display: flex;
          flex-direction: column;
          justify-content: space-between;
          user-select: none;
        }
        .fc-lightbox-toolbar {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          padding: 14px 20px;
          background: linear-gradient(180deg, rgba(15,23,42,0.75) 0%, rgba(15,23,42,0) 100%);
          color: #fff;
          z-index: 2;
        }
        .fc-lightbox-title {
          font-size: 14.5px;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .fc-lightbox-title span {
          color: #fda4af;
          font-weight: 600;
        }
        .fc-lightbox-controls {
          display: flex;
          align-items: center;
          gap: 8px;
          flex-shrink: 0;
        }
        .fc-lb-btn {
          border: 1px solid rgba(255,255,255,0.22);
          background: rgba(255,255,255,0.12);
          color: #fff;
          min-width: 36px;
          height: 36px;
          border-radius: 10px;
          font-size: 16px;
          font-weight: 700;
          cursor: pointer;
          transition: background 0.15s;
        }
        .fc-lb-btn:hover:not(:disabled) {
          background: rgba(255,255,255,0.25);
        }
        .fc-lb-btn:disabled {
          opacity: 0.4;
          cursor: not-allowed;
        }
        .fc-lb-percent {
          font-size: 12.5px;
          padding: 0 10px;
          min-width: 58px;
        }
        .fc-lb-close {
          background: rgba(225, 29, 72, 0.85);
          border-color: rgba(225, 29, 72, 0.9);
        }
        .fc-lb-close:hover {
          background: #be123c !important;
        }
        .fc-lightbox-stage {
          flex: 1;
          display: flex;
          align-items: center;
          justify-content: center;
          overflow: hidden;
          touch-action: none;
          padding: 12px;
        }
        .fc-lightbox-img {
          max-width: 90vw;
          max-height: 78vh;
          border-radius: 12px;
          box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
          object-fit: contain;
          will-change: transform;
          pointer-events: none;
        }
        .fc-lightbox-hint {
          text-align: center;
          padding: 10px 16px 16px;
          font-size: 12px;
          color: rgba(255, 255, 255, 0.72);
        }

        /* === HANDOFF TICKET CARD === */
        .fc-handoff-card {
          margin: 0 12px 8px;
          padding: 10px 12px;
          border-radius: 12px;
          border: 1px solid #fcd34d;
          background: #fffbeb;
          font-size: 12.5px;
          color: #78350f;
          box-shadow: var(--shadow-sm);
        }
        .fc-handoff-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          font-weight: 700;
        }
        .fc-handoff-badge {
          background: #fde68a;
          color: #92400e;
          padding: 2px 8px;
          border-radius: 999px;
          font-size: 11px;
          font-family: monospace;
        }
        .fc-handoff-staff-list {
          margin-top: 8px;
          padding-top: 8px;
          border-top: 1px solid #fde68a;
          max-height: 110px;
          overflow-y: auto;
          display: flex;
          flex-direction: column;
          gap: 6px;
        }
        .fc-handoff-staff-msg {
          background: #ffffff;
          border: 1px solid #fde68a;
          border-radius: 8px;
          padding: 6px 9px;
          color: var(--text-main);
        }

        @keyframes fcFadeUp {
          from { opacity: 0; transform: translateY(10px); }
          to { opacity: 1; transform: translateY(0); }
        }
      `}</style>

            {/* HEADER */}
            <header className="fc-header">
                <div className="fc-header-inner">
                    <div>
                        <div className="fc-brand">🌷 FloraConsult</div>
                        <div className="fc-brand-sub">{demo ? "Demo • Đặt hoa và thanh toán mô phỏng" : "Hoa tươi thiết kế thủ công • Giao hỏa tốc 60–90 phút TP.HCM"}</div>
                    </div>
                    <div className="fc-nav-actions">
                        {!demo && <button className="fc-btn fc-btn-outline" onClick={() => setShowTrackModal(true)}>
                            📦 Tra cứu đơn hàng
                        </button>}
                        <button
                            className="fc-btn fc-btn-primary"
                            onClick={() => {
                                setChatOpen(true);
                                setShowGreetingBubble(false);
                            }}
                        >
                            💬 Chat với tư vấn viên
                        </button>
                    </div>
                </div>
            </header>

            {/* HERO BANNER */}
            <section className="fc-hero">
                <div className="fc-hero-inner">
                    <div>
                        <h1>Gửi trọn yêu thương qua từng đóa hoa tươi</h1>
                        <p>
                            {demo ? "Thử hỏi “Tặng mẹ bó hoa nào dưới 500k?” rồi chọn mẫu để đặt thử. Chỉ dùng dữ liệu giả. Nội dung chat có thể được gửi đến Groq." : <>
                            Chọn nhanh mẫu hoa từ bộ sưu tập của tiệm hoặc trò chuyện trực tiếp với chuyên viên tư vấn
                            ở góc màn hình để gợi ý mẫu theo ngân sách, kiểm tra tồn kho và đặt giao hỏa tốc.</>}
                        </p>
                        <div className="fc-hero-badges">
                            <span className="fc-hero-badge">{demo ? "💬 Chat tiếng Việt" : "⚡ Giao hỏa tốc nội thành từ 60 phút"}</span>
                            <span className="fc-hero-badge">{demo ? "🌿 Kho mô phỏng" : "🌿 Kiểm tra hoa tươi theo kho thực tế"}</span>
                            <span className="fc-hero-badge">{demo ? "🎁 Không thu phí" : "🎁 Miễn phí thiệp chúc & Freeship đơn từ 1.5tr"}</span>
                        </div>
                    </div>
                </div>
            </section>

            {/* MAIN CATALOG */}
            <main className="fc-main">
                <div className="fc-filter-box">
                    <div className="fc-search-row">
                        <input
                            type="text"
                            className="fc-search-input"
                            placeholder="Tìm kiếm theo tên mẫu, dịp tặng (sinh nhật, khai trương, kỷ niệm...)"
                            value={searchInput}
                            onChange={(e) => setSearchInput(e.target.value)}
                        />
                        <select
                            className="fc-select"
                            value={selectedArrangement}
                            onChange={(e) => setSelectedArrangement(e.target.value)}
                        >
                            {ARRANGEMENT_FILTERS.map((item) => (
                                <option key={item.value} value={item.value}>
                                    {item.label}
                                </option>
                            ))}
                        </select>
                        <select
                            className="fc-select"
                            value={selectedPriceIdx}
                            onChange={(e) => setSelectedPriceIdx(Number(e.target.value))}
                        >
                            {PRICE_RANGES.map((r, idx) => (
                                <option key={r.label} value={idx}>
                                    {r.label}
                                </option>
                            ))}
                        </select>
                    </div>

                    <div className="fc-pills">
                        {FLOWER_CATEGORIES.map((cat) => (
                            <button
                                key={cat.value}
                                className={`fc-pill ${selectedType === cat.value ? "active" : ""}`}
                                onClick={() => setSelectedType(cat.value)}
                            >
                                {cat.label}
                            </button>
                        ))}
                    </div>
                </div>

                {loadingCatalog ? (
                    <div style={{ textAlign: "center", padding: "48px 0", color: "var(--text-muted)" }}>
                        Đang tải bộ sưu tập hoa tươi...
                    </div>
                ) : catalogError ? (
                    <div style={{ textAlign: "center", padding: "36px", color: "#be123c" }}>
                        ⚠️ {catalogError}
                    </div>
                ) : flowers.length === 0 ? (
                    <div style={{ textAlign: "center", padding: "48px 0", color: "var(--text-muted)" }}>
                        Chưa tìm thấy mẫu hoa phù hợp tiêu chí lọc. Bạn thử nới mức giá hoặc hỏi Hoa Hoa ở góc phải nhé!
                    </div>
                ) : (
                    <div className="fc-grid">
                        {flowers.map((item) => (
                            <article key={item.id} className="fc-card">
                                <div className="fc-card-img-wrap">
                                    <img
                                        className="fc-card-img"
                                        src={item.image_url || "https://placehold.co/400x300/f1f5f9/1b4332?text=FloraConsult"}
                                        alt={item.name}
                                        onError={(e) => {
                                            e.currentTarget.src = "https://placehold.co/400x300/f1f5f9/1b4332?text=FloraConsult";
                                        }}
                                    />
                                    <span className={`fc-stock-tag ${item.in_stock ? "fc-stock-in" : "fc-stock-out"}`}>
                                        {item.in_stock ? `Còn ${item.available_qty} mẫu` : "Đặt trước ≥ 3 ngày"}
                                    </span>
                                    <span className="fc-prep-tag">⏱ Cắm ~{item.prep_minutes}p</span>
                                </div>

                                <div className="fc-card-body">
                                    <h3 className="fc-card-title">{item.name}</h3>
                                    <p className="fc-card-desc">{item.description || "Thiết kế hoa tươi tuyển chọn trong ngày."}</p>

                                    <div className="fc-price-row">
                                        <span className="fc-price">{item.price_display}</span>
                                        {item.old_price > item.price && (
                                            <span className="fc-old-price">{formatVnd(item.old_price)}</span>
                                        )}
                                    </div>

                                    <div className="fc-card-actions">
                                        <button
                                            className="fc-btn fc-btn-outline"
                                            onClick={() => handleOpenDetailModal(item.id)}
                                            disabled={loadingDetail}
                                        >
                                            Chi tiết
                                        </button>
                                        <button
                                            className="fc-btn fc-btn-primary"
                                            onClick={() => handleQuickOrderFromCard(item)}
                                        >
                                            {demo ? "Đặt thử" : "Đặt ngay"}
                                        </button>
                                    </div>
                                </div>
                            </article>
                        ))}
                    </div>
                )}
            </main>

            {/* FLOATING CONSULTANT AVATAR (KHI THU GỌN) */}
            {!chatOpen && (
                <div className="fc-widget-launcher">
                    {showGreetingBubble && (
                        <div className="fc-greeting-bubble" onClick={() => setChatOpen(true)}>
                            <button
                                className="fc-greeting-close"
                                onClick={(e) => {
                                    e.stopPropagation();
                                    setShowGreetingBubble(false);
                                }}
                                aria-label="Đóng lời chào"
                            >
                                ×
                            </button>
                            <strong>Hoa Hoa • Tư vấn viên</strong>
                            <div style={{ marginTop: 3 }}>
                                Chào bạn! Bạn đang tìm hoa tặng dịp gì hay cần giao gấp để mình gợi ý mẫu nhé? 🌷
                            </div>
                        </div>
                    )}
                    <button
                        className="fc-avatar-btn"
                        onClick={() => {
                            setChatOpen(true);
                            setShowGreetingBubble(false);
                        }}
                        title="Trò chuyện với chuyên viên tư vấn"
                    >
                        <ConsultantAvatar size={64} showBadge />
                    </button>
                </div>
            )}

            {/* FLOATING CHAT WINDOW (KHI MỞ) */}
            {chatOpen && (
                <section className="fc-chat-window" aria-label="Cửa sổ tư vấn trực tuyến">
                    <div className="fc-chat-header">
                        <div className="fc-chat-header-info">
                            <ConsultantAvatar size={40} showBadge />
                            <div>
                                <div style={{ fontWeight: 700, fontSize: 14.5 }}>Hoa Hoa • Tư vấn hoa tươi</div>
                                <div style={{ fontSize: 11.5, opacity: 0.88 }}>{demo ? "Demo • Không nhập thông tin thật" : "Trực tuyến • Hỗ trợ chọn mẫu & đặt giao"}</div>
                            </div>
                        </div>
                        <div style={{ display: "flex", gap: 6 }}>
                            <button
                                className="fc-btn"
                                style={{ background: "rgba(255,255,255,0.16)", color: "#fff", padding: "5px 9px", fontSize: 12 }}
                                onClick={handleResetConversation}
                                title="Bắt đầu cuộc trò chuyện mới"
                            >
                                Mới
                            </button>
                            <button
                                className="fc-btn"
                                style={{ background: "rgba(255,255,255,0.16)", color: "#fff", padding: "5px 10px", fontSize: 14 }}
                                onClick={() => setChatOpen(false)}
                                title="Thu gọn"
                            >
                                −
                            </button>
                        </div>
                    </div>

                    {stageBadge && (
                        <div
                            style={{
                                background: stageBadge.bg,
                                color: stageBadge.color,
                                padding: "6px 14px",
                                fontSize: 12,
                                fontWeight: 600,
                                borderBottom: "1px solid rgba(0,0,0,0.05)",
                            }}
                        >
                            ● {stageBadge.text}
                        </div>
                    )}

                    <div className="fc-chat-messages">
                        {messages.map((m) => (
                            <div key={m.id} className={`fc-bubble-row ${m.role}`}>
                                {m.role === "assistant" && <ConsultantAvatar size={28} showBadge={false} />}
                                <div className={`fc-bubble ${m.role}`}>
                                    <FormattedMessage text={m.content} />

                                    {/* Thẻ sản phẩm gợi ý ngay trong chat */}
                                    {m.cards && m.cards.length > 0 && (
                                        <div className="fc-mini-cards">
                                            {m.cards.map((c) => {
                                                const cardImg =
                                                    c.image ||
                                                    c.image_url ||
                                                    "https://placehold.co/400x400/f1f5f9/1b4332?text=Hoa";
                                                return (
                                                    <div key={c.id} className="fc-mini-card">
                                                        <div
                                                            className="fc-mini-img-wrap"
                                                            title="Bấm để xem ảnh toàn màn hình & phóng to"
                                                            onClick={() =>
                                                                setLightboxImage({
                                                                    src: cardImg,
                                                                    alt: c.name,
                                                                    subtitle: c.price_display || "",
                                                                })
                                                            }
                                                        >
                                                            <img src={cardImg} alt={c.name} />
                                                            <span className="fc-mini-zoom-badge">🔍</span>
                                                        </div>

                                                        <div style={{ flex: 1, minWidth: 0 }}>
                                                            <div
                                                                style={{
                                                                    fontWeight: 700,
                                                                    fontSize: 12.5,
                                                                    whiteSpace: "nowrap",
                                                                    overflow: "hidden",
                                                                    textOverflow: "ellipsis",
                                                                }}
                                                            >
                                                                {c.name}
                                                            </div>
                                                            <div style={{ color: "var(--accent)", fontWeight: 700, fontSize: 12 }}>
                                                                {c.price_display}
                                                            </div>
                                                            <div style={{ display: "flex", gap: 6, marginTop: 5 }}>
                                                                <button
                                                                    className="fc-btn fc-btn-outline"
                                                                    style={{ padding: "3px 8px", fontSize: 11 }}
                                                                    onClick={() =>
                                                                        handleSendMessage(`Xem chi tiết ${c.name}`, {
                                                                            action: "view_detail",
                                                                            flower_id: String(c.id),
                                                                        })
                                                                    }
                                                                >
                                                                    Chi tiết
                                                                </button>
                                                                <button
                                                                    className="fc-btn fc-btn-primary"
                                                                    style={{ padding: "3px 8px", fontSize: 11 }}
                                                                    onClick={() =>
                                                                        handleSendMessage(`Đặt 1 ${c.name}`, {
                                                                            action: "order_flower",
                                                                            flower_id: String(c.id),
                                                                            quantity: 1,
                                                                        })
                                                                    }
                                                                >
                                                                    {demo ? "Đặt thử" : "Đặt mẫu"}
                                                                </button>
                                                            </div>
                                                        </div>
                                                    </div>
                                                );
                                            })}
                                        </div>
                                    )}

                                    {/* Thẻ QR thanh toán VietQR Sandbox */}
                                    {m.paymentQr && (
                                        <div className="fc-qr-box">
                                            <img src={m.paymentQr.qr_url} alt="Mã QR thanh toán" />
                                            {m.paymentQr.status === "PAID" ? (
                                                <div style={{ marginTop: 8, color: "#15803d", fontWeight: 700, fontSize: 13 }}>
                                                    ✅ Đã thanh toán thành công
                                                </div>
                                            ) : (
                                                <button
                                                    className="fc-btn fc-btn-accent"
                                                    style={{ marginTop: 8, width: "100%" }}
                                                    disabled={confirmingQrId === m.paymentQr.order_id}
                                                    onClick={() => handleMockQrConfirm(m.paymentQr.order_id)}
                                                >
                                                    {confirmingQrId === m.paymentQr.order_id
                                                        ? "Đang xác nhận..."
                                                        : "⚡ Giả lập đã quét QR thanh toán"}
                                                </button>
                                            )}
                                        </div>
                                    )}
                                </div>
                            </div>
                        ))}

                        {sendingChat && (
                            <div className="fc-bubble-row assistant">
                                <ConsultantAvatar size={28} showBadge={false} />
                                <div className="fc-bubble assistant" style={{ color: "var(--text-muted)", fontStyle: "italic" }}>
                                    Hoa Hoa đang soạn tư vấn...
                                </div>
                            </div>
                        )}
                        <div ref={chatEndRef} />
                    </div>

                    <HandoffCard
                        ticket={handoffTicket}
                        onResumeAI={() => handleSendMessage("Quay lại trợ lý AI")}
                    />

                    <div className="fc-chips">
                        {quickSuggestions.map((sug) => (
                            <button key={sug} className="fc-chip" onClick={() => handleSendMessage(sug)}>
                                {sug}
                            </button>
                        ))}
                    </div>

                    <form
                        className="fc-chat-input-bar"
                        onSubmit={(e) => {
                            e.preventDefault();
                            handleSendMessage();
                        }}
                    >
                        <input
                            type="text"
                            className="fc-chat-input"
                            maxLength={1200} placeholder={demo ? "Tìm hoa theo dịp hoặc ngân sách…" : "Nhập yêu cầu tìm hoa hoặc thông tin giao hàng..."}
                            value={chatInput}
                            onChange={(e) => setChatInput(e.target.value)}
                        />
                        <button type="submit" className="fc-btn fc-btn-primary" disabled={sendingChat}>
                            Gửi
                        </button>
                    </form>
                </section>
            )}

            {/* MODAL CHI TIẾT SẢN PHẨM */}
            {detailModalData && (
                <div className="fc-modal-backdrop" onClick={() => setDetailModalData(null)}>
                    <div className="fc-modal" onClick={(e) => e.stopPropagation()}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "start", gap: 12 }}>
                            <div>
                                <h2 style={{ margin: 0, fontSize: 21, color: "var(--primary)" }}>
                                    {detailModalData.name}{" "}
                                    <span style={{ fontSize: 13, fontWeight: 500, color: "var(--text-muted)" }}>
                                        #{detailModalData.id}
                                    </span>
                                </h2>
                            </div>
                            <button className="fc-btn fc-btn-outline" onClick={() => setDetailModalData(null)}>
                                Đóng
                            </button>
                        </div>

                        <div style={{ display: "grid", gridTemplateColumns: "1fr 1.25fr", gap: 18, marginTop: 16 }}>
                            <img
                                src={detailModalData.image_url || "https://placehold.co/400x400/f1f5f9/1b4332?text=FloraConsult"}
                                alt={detailModalData.name}
                                style={{ width: "100%", borderRadius: 14, objectFit: "cover", height: "100%", maxHeight: 330 }}
                            />

                            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                                <div style={{ fontSize: 22, fontWeight: 800, color: "var(--accent)" }}>
                                    {detailModalData.price_display}
                                </div>

                                {/* Thành phần (chỉ kể tên hoa) */}
                                <div>
                                    <div className="fc-detail-section-label">Thành phần hoa</div>
                                    <div style={{ fontSize: 13.5, color: "var(--text-main)", lineHeight: 1.5 }}>
                                        {getFlowerNamesOnly(detailModalData)}
                                    </div>
                                </div>

                                {/* Mô tả dạng cửa sổ trượt */}
                                <div>
                                    <div className="fc-detail-section-label">Mô tả chi tiết</div>
                                    <div className="fc-desc-scrollbox">
                                        {detailModalData.description ||
                                            "Mẫu hoa được thiết kế thủ công từ hoa tươi tuyển chọn trong ngày, phù hợp làm quà tặng tinh tế và trang trọng."}
                                    </div>
                                </div>

                                {/* Tag từ DB */}
                                {Array.isArray(detailModalData.tags) && detailModalData.tags.length > 0 && (
                                    <div>
                                        <div className="fc-detail-section-label">Phù hợp & Phong cách</div>
                                        <div className="fc-tag-list">
                                            {detailModalData.tags.map((tag, idx) => (
                                                <span key={`${tag}-${idx}`} className="fc-tag-chip">
                                                    #{tag}
                                                </span>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                <div style={{ display: "flex", gap: 10, marginTop: "auto", paddingTop: 6 }}>
                                    <button
                                        className="fc-btn fc-btn-outline"
                                        style={{ flex: 1 }}
                                        onClick={() => {
                                            const item = detailModalData;
                                            setDetailModalData(null);
                                            handleSendMessage(`Tư vấn thêm cho mình về mẫu ${item.name}`, {
                                                action: "view_detail",
                                                flower_id: String(item.id),
                                            });
                                        }}
                                    >
                                        💬 Hỏi tư vấn viên
                                    </button>
                                    <button
                                        className="fc-btn fc-btn-primary"
                                        style={{ flex: 1 }}
                                        onClick={() => handleQuickOrderFromCard(detailModalData)}
                                    >
                                        {demo ? "🛒 Đặt thử mẫu này" : "🛒 Đặt mẫu này ngay"}
                                    </button>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            )}

            {/* MODAL TRA CỨU ĐƠN HÀNG */}
            {showTrackModal && (
                <div className="fc-modal-backdrop" onClick={() => setShowTrackModal(false)}>
                    <div className="fc-modal" onClick={(e) => e.stopPropagation()}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <h2 style={{ margin: 0, fontSize: 19, color: "var(--primary)" }}>📦 Tra cứu trạng thái đơn hàng</h2>
                            <button className="fc-btn fc-btn-outline" onClick={() => setShowTrackModal(false)}>
                                Đóng
                            </button>
                        </div>
                        <form onSubmit={handleTrackOrderSubmit} style={{ display: "flex", gap: 8, marginTop: 14 }}>
                            <input
                                type="text"
                                className="fc-search-input"
                                placeholder="Nhập mã đơn (FLORA-...) hoặc số điện thoại đặt hàng"
                                value={trackQuery}
                                onChange={(e) => setTrackQuery(e.target.value)}
                            />
                            <button type="submit" className="fc-btn fc-btn-primary" disabled={trackingLoading}>
                                {trackingLoading ? "Đang tìm..." : "Tra cứu"}
                            </button>
                        </form>

                        <div style={{ marginTop: 16, display: "flex", flexDirection: "column", gap: 10 }}>
                            {trackedOrders.map((ord) => (
                                <div
                                    key={ord.order_id}
                                    style={{ border: "1px solid var(--border)", borderRadius: 12, padding: 12, fontSize: 13.5 }}
                                >
                                    <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700 }}>
                                        <span>Mã đơn: {ord.order_id}</span>
                                        <span style={{ color: "var(--primary)" }}>
                                            {ord.order_status} • {ord.payment_status}
                                        </span>
                                    </div>
                                    <div style={{ marginTop: 4, color: "var(--text-muted)" }}>
                                        Giao lúc {ord.delivery_time} ngày {ord.delivery_date} tới {ord.delivery_address}
                                    </div>
                                    <div style={{ marginTop: 4, fontWeight: 700 }}>
                                        Tổng tiền: {formatVnd(ord.total_amount)}
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>
            )}
            {/* LIGHTBOX XEM ẢNH TOÀN MÀN HÌNH */}
            <ImageLightbox image={lightboxImage} onClose={() => setLightboxImage(null)} />
        </div>
    );
}