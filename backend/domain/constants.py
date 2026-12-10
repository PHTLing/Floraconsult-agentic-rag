FLOWER_TYPE_ALIASES: dict[str, list[str]] = {
    "hoa hướng dương": ["hoa hướng dương", "hướng dương", "sunflower"],
    "hoa hồng": ["hoa hồng", "hồng", "rose", "only rose"],
    "hoa sen đá": ["hoa sen đá", "sen đá", "succulent"],
    "hoa cúc": ["hoa cúc", "cúc", "daisy", "tana"],
    "hoa ly": ["hoa ly", "ly", "lily", "loa kèn"],
    "hoa lan": ["hoa lan", "lan", "orchid", "mokra", "vũ nữ"],
    "hoa baby": ["hoa baby", "baby"],
    "hoa tulip": ["hoa tulip", "tulip"],
    "hoa đồng tiền": ["hoa đồng tiền", "đồng tiền", "gerbera"],
    "hoa cẩm chướng": ["hoa cẩm chướng", "cẩm chướng", "carnation"],
    "hoa cẩm tú cầu": ["hoa cẩm tú cầu", "cẩm tú cầu", "hydrangea"],
    "hoa mẫu đơn": ["hoa mẫu đơn", "mẫu đơn", "peony"],
    "hoa cát tường": ["hoa cát tường", "cát tường", "lisianthus"],
    "hoa lan hồ điệp": ["hoa lan hồ điệp", "lan hồ điệp", "phalaenopsis"],
    "hoa sen": ["hoa sen", "sen"],
    "hoa thiên điểu": ["hoa thiên điểu", "thiên điểu"],
}

COLOR_ALIASES: dict[str, list[str]] = {
    "đỏ": ["đỏ", "red", "ruby"],
    "vàng": ["vàng", "yellow", "gold"],
    "trắng": ["trắng", "white"],
    "hồng": ["màu hồng", "tông hồng", "hồng phấn", "hồng pastel", "pink"],
    "cam": ["cam", "orange", "cam đào"],
    "tím": ["tím", "purple", "violet", "lavender"],
    "xanh lá": ["xanh lá", "green"],
    "xanh dương": ["xanh dương", "blue"],
    "xanh ngọc": ["xanh ngọc", "turquoise", "mint"],
}

STYLE_ALIASES: dict[str, list[str]] = {
    "đơn giản": ["đơn giản", "simple", "minimal", "tối giản"],
    "sang trọng": ["sang trọng", "luxury", "elegant", "cao cấp", "vip"],
    "nhẹ nhàng": ["nhẹ nhàng", "gentle", "soft", "tinh tế", "dịu dàng"],
    "hiện đại": ["hiện đại", "modern", "trẻ trung"],
    "pastel": ["pastel"],
    "rực rỡ": ["rực rỡ", "nổi bật", "tươi sáng"],
}

FUNERAL_KEYWORDS: list[str] = [
    "chia buồn",
    "tang lễ",
    "hoa tang",
    "kính viếng",
    "phúng điếu",
    "viếng đám",
    "đám tang",
    "vòng hoa tang",
    "thành kính phân ưu",
]

OCCASION_ALIASES: dict[str, list[str]] = {
    "sinh nhật": ["sinh nhật", "birthday"],
    "tình yêu": ["tình yêu", "người yêu", "valentine", "kỷ niệm", "tỏ tình", "cầu hôn", "vợ", "bạn gái"],
    "khai trương": ["khai trương", "chúc mừng", "tân gia", "thành công", "kệ hoa"],
    "tốt nghiệp": ["tốt nghiệp", "graduation", "ra trường"],
    "cảm ơn": ["cảm ơn", "tri ân", "nhà giáo", "20/11", "8/3", "20/10", "tặng mẹ"],
    "chia buồn": FUNERAL_KEYWORDS,
}

ARRANGEMENT_ALIASES: dict[str, list[str]] = {
    "stand": ["kệ hoa", "kệ chúc mừng", "vòng hoa", "lẵng hoa khai trương"],
    "basket": ["giỏ hoa", "lẵng hoa"],
    "box": ["hộp hoa", "vali hoa", "túi hoa"],
    "pot": ["chậu hoa", "bình hoa", "lan hồ điệp", "sen đá"],
    "bouquet": ["bó hoa", "bó "],
}

# Bảng cước giao hàng hỏa tốc nội thành / ngoại thành (VND)
SHIPPING_ZONES: dict[str, dict] = {
    "inner_central": {
        "label": "Nội thành trung tâm (Q1, Q3, Q4, Q5, Q10, Bình Thạnh, Phú Nhuận)",
        "keywords": ["quận 1", "q1", "q.1", "quận 3", "q3", "q.3", "quận 4", "q4", "quận 5", "q5", "quận 10", "q10", "bình thạnh", "phú nhuận"],
        "standard_fee": 30000,
        "express_fee": 55000,
        "eta_minutes": 90,
    },
    "inner_outer": {
        "label": "Nội thành mở rộng (Q2, Q6, Q7, Q8, Q11, Tân Bình, Tân Phú, Gò Vấp, Thủ Đức)",
        "keywords": ["quận 2", "q2", "quận 6", "q6", "quận 7", "q7", "quận 8", "q8", "quận 11", "q11", "tân bình", "tân phú", "gò vấp", "thủ đức"],
        "standard_fee": 45000,
        "express_fee": 80000,
        "eta_minutes": 120,
    },
    "suburban": {
        "label": "Ngoại thành (Q9, Q12, Bình Tân, Hóc Môn, Bình Chánh, Nhà Bè)",
        "keywords": ["quận 9", "q9", "quận 12", "q12", "bình tân", "hóc môn", "bình chánh", "nhà bè", "củ chi"],
        "standard_fee": 65000,
        "express_fee": 110000,
        "eta_minutes": 150,
    },
}

FREE_SHIPPING_THRESHOLD = 1_500_000  # Miễn phí ship tiêu chuẩn cho đơn từ 1.5tr