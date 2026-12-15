# 🌿 FloraConsult · Agentic RAG for flower shopping

**[Try the live demo ↗](https://floraconsult-agentic-rag-production.up.railway.app/)** · Vietnamese chat · React + FastAPI · Deployed on Railway

FloraConsult helps shoppers find flowers in Vietnamese, refine a shortlist and place an order. **LangGraph** carries context across turns. **Hybrid search** ranks bouquets, and **SQLite transactions** handle the materials needed to fulfill each order.

[Architecture](#architecture) · [Retrieval](#hybrid-retrieval) · [Checkout](#checkout-and-fulfillment) · [Quickstart](#quickstart)

> **Try this in the demo** · “Tìm bó hoa hồng tặng sinh nhật dưới 600k.”  
> Then ask “Có mẫu nào rẻ hơn không?” in the same chat. Use fictional details and stop before confirming an order.

Finding a relevant bouquet answers only half the question. Two arrangements can share the same stems, and a shop may have enough roses for one bouquet but too little filler for two. FloraConsult combines **hybrid retrieval** with **recipe-level inventory** so the assistant can explain the options before asking the shopper to confirm an order.

| Engineering decision | Why it matters |
|---|---|
| [LangGraph routing](backend/agent/router.py) with SQLite checkpoints | A shopper can select a previous result or correct an address without starting over. |
| [SQLite FTS5 + ChromaDB](backend/services/catalog_service.py) | Exact product names and semantic descriptions contribute to the same ranking. |
| [Local inference](backend/core/llm.py) with Ollama and [CPU embeddings](backend/db/vector.py) | FastEmbed runs ONNX embeddings on CPU, leaving GPU memory available for the chat model. |
| [Transactional order service](backend/services/order_service.py) | Python services calculate totals, reserve materials and record payment transitions. |

## Architecture

Each message runs **one routed handler**. The next turn resumes the conversation using the same `session_id` as the LangGraph `thread_id`. The [graph](backend/agent/graph.py) saves state in `checkpoints.db`, separate from the catalog and order records in `flora.db`.

```mermaid
flowchart TD
    UI["React + Vite · chat and product cards"] --> API["FastAPI · POST /api/chat"]
    API --> R["Intent classifier · rules and structured LLM output"]
    R --> S["Search or detail"]
    R --> C["Checkout"]
    R --> T["Order tracking or customer profile"]
    R --> F["Small talk, floral advice or staff handoff"]
    S --> H["Hybrid retrieval and catalog lookup"]
    H --> V["ChromaDB"]
    H --> DB["SQLite · FTS5, recipes, stock and orders"]
    C --> O["Inventory, shipping and payments"]
    O --> DB
    T --> DB
    J["APScheduler · expiry and aftercare"] --> DB
```

The [router](backend/agent/router.py) checks active handoffs and checkout state before applying fast rules. Ambiguous messages go to a structured LLM classifier. The graph routes to one of **eight handlers**, including a [floral advisor](backend/agent/nodes/advisor.py) that matches care guides and a [staff handoff](backend/agent/nodes/human_handoff.py) for requests such as custom arrangements.

### One conversation across four turns

Follow a single session from search to an address correction. These are illustrative inputs.

| Shopper | What the system needs to resolve |
|---|---|
| “Tìm bó hồng màu hồng dưới 600k tặng sinh nhật.” | Extract the budget, arrangement, flower and color. Rank candidates and return product cards. |
| “Cho mình xem mẫu đầu tiên.” | Resolve the reference against previous results and load product details. |
| “Mình lấy hai bó, giao đến Quận 3.” | Check materials for both bouquets and collect missing delivery details. |
| “Sửa địa chỉ thành 12 Nguyễn Đình Chiểu, Quận 1, TP.HCM.” | Update the draft, recalculate shipping and ask for any remaining details before review. |

The [frontend client](frontend/src/api/chat.js) also sends card actions. The [API](backend/api/routes.py) accepts a message or a UI action and returns a reply with structured fields such as `intent`, `frontend_cards`, `checkout_stage` and `order_draft`.

## Hybrid retrieval

### Build the catalog offline

1. [Clean the raw JSON](pipelines/clean_catalog.py). Skip missing or duplicate IDs, parse VND prices, extract material quantities and infer attributes from Vietnamese aliases.
2. [Build both indexes](pipelines/build_index.py). Store products, materials and recipes in SQLite. [Database triggers](backend/db/sqlite.py) synchronize FTS5. Embed a document containing the product name, arrangement, ingredients, tags and description in ChromaDB.
3. Optionally [seed inventory](pipelines/seed_inventory.py) in a disposable database to exercise shortages and preorder handling.

### Rank candidates online

The [search node](backend/agent/nodes/search.py) requests up to 15 results. The [catalog service](backend/services/catalog_service.py) applies corresponding filters to lexical and vector retrieval, then combines candidates by product ID.

```mermaid
flowchart TD
    Q["Vietnamese query and filters"] --> L["FTS5 · BM25 top 12"]
    Q --> V["ChromaDB · top 12"]
    L --> R["Reciprocal Rank Fusion"]
    V --> R
    R --> D{"At least 2 candidates or last pass?"}
    D -->|No| A["Relax color first, then flower type"]
    A --> L
    A --> V
    D -->|Yes| B["Check availability and apply boosts"]
    B --> P["Ranked products and relaxation flag"]
```

**Why rank fusion?** FTS and vector scores have different scales. Each hit contributes `1 / (60 + rank)` to its product’s cumulative score. The service adds `0.05` for a normalized query substring in the name and `0.01` for available stock.

**What stays fixed?** Relaxation preserves the price bounds, arrangement and funeral-product policy. Scores accumulate across passes. The service checks up to 20 IDs in insertion order before final sorting, so candidate order can affect recall. This is a useful boundary to test on larger catalogs.

**Which products reach the UI?** The search node also looks for named ingredients. On the multi-candidate path it gives the model up to five candidates, then builds cards only from IDs in that set. If no valid selection survives, it uses the first three. A “xem thêm” request can skip model selection and show unseen products.

## Checkout and fulfillment

The [checkout node](backend/agent/nodes/checkout.py) combines rule-based parsing with structured LLM extraction. It maintains a draft, resolves product references, merges address corrections and requests confirmation before creating the order.

**Worked example** · A bouquet needs 10 roses and 2 stems of baby's breath. With 25 roses and 3 filler stems available, the shop can assemble only **one** bouquet. The [inventory service](backend/services/inventory_service.py) aggregates shared materials across order lines before reservation.

| Stage | Decision or state transition |
|---|---|
| Delivery | [Shipping](backend/services/shipping_payment_service.py) checks the route cache, supports Goong and OpenStreetMap lookups, and includes zone-based fallback. The order total includes the final delivery fee. |
| Stock | Standard orders reserve materials. The preorder path records procurement needs for a future delivery, with a default minimum lead time of three days. |
| Confirmation | Order creation uses SQLite `BEGIN IMMEDIATE`. COD confirms the order with `COD_UNPAID`. Bank transfer creates a `PENDING_PAYMENT` order with a VietQR payment and a default 30-minute hold. |
| Payment | The webhook handler checks the transfer reference, rejects underpayment and handles already-paid records. Successful payment confirms the order and commits reserved stock for standard orders. |
| Follow-up | The [API scheduler](backend/api/main.py) checks expired reservations every minute and runs [aftercare tasks](backend/services/crm_aftercare_service.py) every five minutes. Tracking and cancellation are available through the API. |

## Quickstart

Use Python 3.11, SQLite with FTS5, Node.js 20 with npm, and a running Ollama server. These Bash commands use the bundled SQLite and ChromaDB files in `data/storage/`. Allow time for the first model download.

```bash
git clone https://github.com/PHTLing/Floraconsult-agentic-rag.git
cd Floraconsult-agentic-rag
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[pipeline,dev]'
export LLM_PROVIDER=ollama
ollama pull qwen3:4b
python -m uvicorn backend.api.main:app --host 127.0.0.1 --port 8000
```

In another terminal, open the repository root and run the UI.

```bash
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite. Check [API health](http://127.0.0.1:8000/health) or explore [Swagger UI](http://127.0.0.1:8000/docs). To exercise the graph directly through HTTP, run the following request and reuse the session ID for follow-ups.

```bash
curl -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"demo-01","message":"Tìm bó hoa hồng dưới 600k tặng sinh nhật"}'
```

<details>
<summary><strong>Optional · Rebuild the indexes with two synthetic bouquets</strong></summary>


Stop the API and use a disposable clone. Create `data/raw/` if needed. The raw catalog is absent from the default branch. For a small local demo, save this synthetic array as `data/raw/database_hoa_v2.json`. Both products share a material so you can inspect how the recipes interact.

```json
[
  {
    "id": "F001",
    "ten_hoa": "Bó hồng phấn",
    "gia_moi": 490000,
    "thanh_phan": ["Hoa hồng hồng: 10", "Hoa baby: 2"],
    "tags": ["sinh nhật", "bó hoa", "màu hồng"],
    "mo_ta": "Bó hoa hồng phấn nhẹ nhàng tặng sinh nhật."
  },
  {
    "id": "F002",
    "ten_hoa": "Bó hồng ban mai",
    "gia_moi": 550000,
    "thanh_phan": ["Hoa hồng hồng: 12", "Hoa baby: 3"],
    "tags": ["sinh nhật", "bó hoa", "màu hồng"],
    "mo_ta": "Hoa hồng màu hồng xen hoa baby trắng."
  }
]
```

> [!WARNING]
> The index builder clears catalog, recipe and material tables and resets the Chroma collection. Use a fresh local data directory or back up existing data first.

```bash
python -m pipelines.build_index
python -m uvicorn backend.api.main:app --host 127.0.0.1 --port 8000
```

</details>

### Deployment

The [multi-stage Docker build](dockerfile) compiles the Vite client and copies its output into a Python image. FastAPI serves the UI and API from the same origin. The container keeps seed data separately so it can initialize a mounted `/app/data/storage` volume.

The [provider resolver](backend/core/llm.py) supports `LLM_PROVIDER=auto`, which checks for Gemini credentials first, then Groq, then local Ollama. For hosted providers, install the adapters listed in [requirements.railway.txt](requirements.railway.txt) and set the corresponding environment variables.

> [!NOTE]
> Use synthetic customer details for demos. Address lookups may contact external map services. Review [settings](backend/core/config.py) and [.env.example](.env.example), replace sample credentials and payment details, and restrict mock payment routes before any public deployment.
