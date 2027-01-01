---
title: FloraConsult
emoji: 🌷
colorFrom: pink
colorTo: green
sdk: gradio
sdk_version: 6.34.0
python_version: "3.12"
app_file: app.py
pinned: false
preload_from_hub:
  - sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 config.json,model.safetensors,tokenizer.json,tokenizer_config.json,special_tokens_map.json
---

# FloraConsult · Trợ lý chọn hoa

Trò chuyện bằng tiếng Việt để chọn hoa theo dịp và ngân sách. Chọn “Mẫu nào hợp nhất?” để so sánh mô tả của các bó hoa bằng MiniLM trên ZeroGPU.

Chỉ dùng dữ liệu giả. Thanh toán và giao hàng đều được mô phỏng. Nội dung chat có thể được gửi tới Groq nếu quản trị viên cấu hình khóa.
