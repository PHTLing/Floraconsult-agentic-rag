"""Isolated Space boot. Never point the demo at a user's database."""
import os
import tempfile
from pathlib import Path

storage = Path(tempfile.mkdtemp(prefix="flora-"))
os.environ.update(
    APP_ENV="production", LLM_PROVIDER="groq", SPACE_DEMO="true",
    ANONYMIZED_TELEMETRY="False", GRADIO_ANALYTICS_ENABLED="False",
    STORAGE_DIR=str(storage), SQLITE_DB_PATH=str(storage / "flora.db"),
    CHECKPOINT_DB_PATH=str(storage / "threads.db"), CHROMA_DIR=str(storage / "chroma"),
    TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="2",
)

if os.getenv("SPACE_ID"):
    import spaces
import semantic  # Register the ZeroGPU function before opening any database connections.
from deploy.build_catalog import build

build()

from desk import interface

demo = interface()

if __name__ == "__main__":
    demo.launch(footer_links=[], css="""
      body, .gradio-container { background: #f5f3ed !important }
      .gradio-container .main.fillable, .gradio-container .html-container { padding: 0 !important }
    """)
