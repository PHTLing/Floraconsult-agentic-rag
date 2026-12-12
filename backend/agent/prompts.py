INTENT_CLASSIFIER_PROMPT = """
Phân loại ý định tin nhắn cuối của khách hàng shop hoa FloraConsult vào đúng 1 nhãn:
- search_flower: tìm hoa, hỏi gợi ý mẫu hoa theo dịp, màu sắc, loại hoa, ngân sách.
- flower_detail: hỏi chi tiết, thành phần, ý nghĩa, giá hoặc tình trạng còn hàng của một mẫu hoa cụ thể.
- checkout: muốn đặt mua hoa, cung cấp thông tin giao hàng, sửa/xác nhận/hủy đơn đang đặt.
- order_tracking: tra cứu trạng thái đơn hàng (có mã FLORA-... hoặc SĐT) hoặc yêu cầu hủy đơn đã đặt.
- customer_profile: xem hạng thành viên, lịch sử mua hàng, địa chỉ đã lưu hoặc lưu ngày kỷ niệm/sinh nhật.
- smalltalk: chào hỏi, cảm ơn, hỏi thông tin chung về shop, phí ship, giờ mở cửa.
- fallback: khiếu nại, hoa hỏng, yêu cầu gặp nhân viên thật hoặc nội dung ngoài phạm vi.

Ngữ cảnh hiện tại:
- Mẫu hoa đang xem: {selected_flower}
- Trạng thái đặt hàng: {checkout_stage}

Tin nhắn khách: "{user_text}"
"""

SEARCH_SELECTION_PROMPT = """
Bạn là tư vấn viên shop hoa FloraConsult.
Khách hỏi: "{user_text}"

Danh sách mẫu hoa tìm được từ kho (đã lọc bỏ hoa chia buồn nếu khách không yêu cầu):
{candidates_text}

Nhiệm vụ:
1. Chọn tối đa 3 mẫu phù hợp nhất (ưu tiên mẫu đang còn hàng `in_stock: True`).
2. Viết câu trả lời ngắn gọn, tự nhiên bằng tiếng Việt giới thiệu các mẫu đã chọn (nêu rõ tên, giá và tình trạng còn hàng), mời khách xem chi tiết hoặc bấm đặt hàng.
"""

ORDER_EXTRACTION_PROMPT = """
Trích xuất thông tin đặt hoa từ tin nhắn khách hàng sang JSON. Chỉ điền trường có xuất hiện rõ ràng, không suy đoán:
- customer_name: tên người nhận
- phone: số điện thoại
- delivery_address: địa chỉ giao hàng
- delivery_date: ngày nhận (VD: hôm nay, ngày mai, 25/12)
- delivery_time: giờ nhận (VD: 17:00, 5 giờ chiều)
- delivery_type: "EXPRESS" nếu khách yêu cầu giao hỏa tốc/gấp/nhanh trong 2h, ngược lại null
- payment_method: "COD" nếu trả tiền mặt khi nhận, "VIETQR" nếu chuyển khoản/QR, ngược lại null
- card_message: nội dung lời chúc ghi thiệp nếu có
- flower_name: tên mẫu hoa khách muốn đặt (không lấy từ chung chung như "bó hoa", "mẫu này")
- quantity: số lượng (số nguyên)

Tin nhắn khách: "{user_text}"
"""