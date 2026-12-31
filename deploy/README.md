# Đưa FloraConsult lên Hugging Face Spaces

Dùng nhánh `deploy/huggingface`. Chỉ xuất thư mục tạo bằng `prepare_space.py`.
**Không đồng bộ trực tiếp nhánh Git hay tải cả repository lên Space.**
Lịch sử Git và SQLite gốc chứa bản ghi khách hàng, đơn hàng và cấu hình cũ.

## Cấu hình một lần

1. [Tạo Space](https://huggingface.co/new-space) riêng cho demo. Chọn **Docker → Blank**, **CPU Basic (Free)**, chọn Public nếu muốn chia sẻ mã nguồn đã lọc. Không bật phần cứng hoặc lưu trữ trả phí.
2. Trong Settings của Space, thêm **Secret** `GROQ_API_KEY`. Có thể đặt **Variable** `GROQ_MODEL` nếu cần đổi model Groq. Mặc định dùng `llama-3.3-70b-versatile`. Khi thiếu key hoặc Groq từ chối yêu cầu, chat dùng luật, tìm kiếm cục bộ và câu trả lời dự phòng.
3. Tạo [HF token](https://huggingface.co/settings/tokens) chỉ có quyền ghi Space này. Trong [GitHub Actions secrets](https://github.com/PHTLing/Floraconsult-agentic-rag/settings/secrets/actions), thêm **Secret** `HF_TOKEN`. Trong [Actions variables](https://github.com/PHTLing/Floraconsult-agentic-rag/settings/variables/actions), thêm **Variable** `HF_SPACE_ID` dạng `ten-tai-khoan/ten-space`.
4. Push lên nhánh deploy để chạy [workflow](https://github.com/PHTLing/Floraconsult-agentic-rag/actions/workflows/huggingface.yml). Nếu chỉ vừa thêm cấu hình, có thể kích hoạt bằng các lệnh dưới đây từ bản clone sạch. Workflow kiểm thử trước khi tải thư mục đã lọc lên Space. Không có `HF_SPACE_ID` thì chỉ kiểm thử. Không cần đổi nhánh mặc định hay merge vào main.

```bash
git switch deploy/huggingface
git pull --ff-only origin deploy/huggingface
git commit --allow-empty -m "Publish configured Space"
git push origin HEAD:refs/heads/deploy/huggingface
```

5. Đợi Space báo **Running**. Mở đường dẫn trực tiếp từ Space, kiểm tra `/health`, hỏi “Tìm bó hoa hồng tặng sinh nhật dưới 600k”, chọn **Đặt thử**, xác nhận và bấm thanh toán mô phỏng. Kiểm tra lại trong cửa sổ ẩn danh trước khi đưa URL vào CV. Trạng thái `/health` chỉ cho biết cấu hình, không kiểm tra hạn mức Groq.

## Thử cục bộ hoặc tải lên thủ công

Từ thư mục gốc, dùng Python 3.11+ và một đường dẫn đầu ra **chưa tồn tại**. Dockerfile nhận thư mục đã xuất làm build context.

```bash
python deploy/prepare_space.py ../flora-space
docker build -t flora-demo ../flora-space
docker run --rm -p 127.0.0.1:7860:7860 flora-demo
```

Mở http://localhost:7860. Để dùng Groq, cấu hình key trong môi trường shell rồi thêm `-e GROQ_API_KEY` trước tên image. Không ghi key vào file. Nếu không dùng GitHub Actions, đăng nhập bằng `hf auth login` và chạy `hf upload ten-tai-khoan/ten-space ../flora-space . --repo-type space`. Dùng Space mới để tránh lưu lại file từ bản triển khai cũ.

## Dữ liệu và giới hạn

- Bước xuất chỉ lấy ba bảng sản phẩm, nguyên liệu và công thức. Kho demo khởi tạo 100 đơn vị mỗi nguyên liệu, không sao chép các lượt giữ hàng. Docker tạo SQLite, FTS5 và Chroma mới và tải model FastEmbed khi build. Không tải cơ sở dữ liệu cũ, checkpoint, Git hoặc .env lên Space.
- Dùng một Uvicorn worker trên cổng 7860, giới hạn tổng cộng 12 lượt chat/phút. Một lượt có thể gọi Groq nhiều lần. CPU miễn phí có thể ngủ khi không hoạt động. Lưu trữ tạm có thể mất khi khởi động lại.
- Không dùng thông tin cá nhân. Nội dung có thể gửi đến Groq. Chat, đơn và thanh toán thử lưu tạm. Địa chỉ và số điện thoại được điền giả, tính phí giao hàng ngoại tuyến. Chỉ phiên tạo đơn được xác nhận QR mô phỏng. Tắt API quản trị, webhook, tra cứu khách hàng, đơn và hỗ trợ nhân viên. Không dùng bản này cho khách hàng thật.
- Nếu dữ liệu đã commit trên GitHub là dữ liệu thật, cần xử lý riêng quyền truy cập, lịch sử Git và thay khóa đã lộ. Việc xuất bản sạch không xóa dữ liệu cũ trên GitHub.
