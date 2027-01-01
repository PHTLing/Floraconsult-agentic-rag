# FloraConsult trên Gradio và ZeroGPU

Nhánh `deploy/gradio` dùng Gradio 6, Python 3.12 và ZeroGPU. Thư mục `space/` chứa giao diện. Gradio gọi các hàm xử lý Python của Floral Assistant và giữ trạng thái riêng cho từng phiên. Không cần chạy Node.js hoặc Docker.

## Dùng thử

1. Đăng nhập tài khoản có quyền truy cập [Space riêng tư](https://huggingface.co/spaces/LingLing236/floral-assistant).
2. Chọn ngân sách ở thanh bên hoặc mở menu trên điện thoại. Thử “Tìm bó hoa hồng tặng sinh nhật dưới 600k”.
3. Chọn **Mẫu nào hợp nhất?** để dùng MiniLM trên ZeroGPU so sánh yêu cầu với tên và mô tả các mẫu đang gợi ý. Khi hết lượt GPU, tìm kiếm bằng CPU và các chức năng khác vẫn hoạt động.
4. Thử **Chi tiết → Đặt thử → Xác nhận đặt thử → Thanh toán mô phỏng**. Không có giao dịch hay giao hàng thật. Chọn **Trò chuyện mới** để bắt đầu phiên khác.

Space đang ở chế độ Private. Người tuyển dụng sẽ cần quyền truy cập. Không đưa đường dẫn riêng tư vào CV như một bản demo công khai.

## Chạy và kiểm tra cục bộ

Từ thư mục gốc, dùng môi trường Python 3.12 riêng. Chọn đường dẫn xuất chưa tồn tại.

```bash
python deploy/prepare_space.py --gradio ../flora-gradio
python -m pip install gradio==6.34.0 -r space/requirements.txt
python deploy/test_gradio.py ../flora-gradio
cd ../flora-gradio
python app.py
```

Lần đầu chạy cần tải các mô hình. Máy không có CUDA sẽ so sánh bằng CPU. Space dùng hàm `@spaces.GPU` trong `semantic.py`. FastEmbed chạy trên CPU khi tạo chỉ mục và tìm kiếm. Ảnh sản phẩm tải từ các URL trong danh mục.

## Dữ liệu và khóa

- Chỉ tải thư mục đã xuất. Không đồng bộ toàn bộ repository, lịch sử Git, cơ sở dữ liệu gốc hoặc tệp .env. Bước xuất chọn ba bảng danh mục, nguyên liệu, công thức và đặt lại tồn kho mẫu.
- SQLite, FTS5 và ChromaDB được khởi tạo trong thư mục tạm mỗi lần ứng dụng khởi động. Không nhập dữ liệu cá nhân. Phiên chat và đơn thử có thể mất khi ứng dụng khởi động lại.
- Không cần khóa Groq để chạy thử các chức năng trên. Nếu muốn bật sinh câu trả lời và phân loại bằng Groq, đặt `GROQ_API_KEY` trong **Settings → Secrets** của Space, tùy chọn `GROQ_MODEL` trong Variables. Khi đó nội dung chat có thể được gửi cho Groq. Không commit khóa.
- Tối đa 12 lượt chat mỗi phút cho toàn ứng dụng. Quota GPU được Hugging Face quản lý riêng.

## Cập nhật

Có thể tải thủ công bằng `hf upload LingLing236/floral-assistant ../flora-gradio . --repo-type space` từ thư mục gốc sau khi đăng nhập Hugging Face. Chỉ dùng bản xuất sạch.

[Workflow Gradio](../.github/workflows/gradio.yml) kiểm thử trên CPU khi push lên `deploy/gradio`. Bước xuất bản tự động tắt nếu chưa cấu hình GitHub Actions. Để bật, đặt secret `HF_TOKEN` chỉ có quyền ghi Space này và variable `GRADIO_SPACE_ID` là `LingLing236/floral-assistant`. Khi push tiếp theo, quy trình chỉ cập nhật Space Gradio riêng tư dùng ZeroGPU. Kiểm tra trạng thái Running và thử so sánh hoa sau khi build xong.
