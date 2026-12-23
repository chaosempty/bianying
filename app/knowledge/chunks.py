import json
import re
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
UNITS = ROOT / "data" / "knowledge" / "processed" / "units.jsonl"


def collection_name():
    version = sha256(UNITS.read_bytes()).hexdigest()[:12]
    return "bianying_e5_v1_" + version


def iter_chunks(tokenizer, size=192, overlap=32):
    if not 0 <= overlap < size:
        raise ValueError("请确保 0 <= overlap < size")

    with UNITS.open(encoding="utf-8") as file:
        for line in file:
            unit = json.loads(line)
            text = unit["text"]
            if re.fullmatch(r"#{1,6} [^\n]+", text):
                continue

            offsets = tokenizer.encode(text, add_special_tokens=False).offsets
            start = 0
            while start < len(offsets):
                stop = min(start + size, len(offsets))
                left = offsets[start][0]
                right = offsets[stop - 1][1]
                piece = text[left:right]
                if piece.strip():
                    yield {
                        **unit,
                        "chunk_id": f"{unit['unit_id']}_t{start}",
                        "char_start": left,
                        "char_end": right,
                        "text": piece,
                    }

                if stop == len(offsets):
                    break
                start = stop - overlap
