"""Optional second pass over a shortlist using the original multilingual encoder."""
import os

if os.getenv("SPACE_ID"):
    import spaces
import torch
from transformers import AutoModel, AutoTokenizer

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEVICE = "cuda" if os.getenv("SPACE_ID") or torch.cuda.is_available() else "cpu"
tokenizer = AutoTokenizer.from_pretrained(MODEL)
encoder = AutoModel.from_pretrained(MODEL).eval().to(DEVICE)


@torch.inference_mode()
def similarity(query, descriptions):
    batch = tokenizer([query, *descriptions], truncation=True, padding=True,
                      max_length=128, return_tensors="pt").to(DEVICE)
    hidden = encoder(**batch).last_hidden_state
    mask = batch["attention_mask"].unsqueeze(-1)
    pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1)
    vectors = torch.nn.functional.normalize(pooled, dim=1)
    return (vectors[1:] @ vectors[0]).cpu().tolist()


if os.getenv("SPACE_ID"):
    @spaces.GPU(duration=10)
    def rank(query, descriptions):
        return similarity(query, descriptions)
else:
    rank = similarity
