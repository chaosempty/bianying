import csv
import json
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "data" / "knowledge"


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    unit_id: str
    source_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    table_no: int = Field(gt=0)
    detector: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    condition: Literal["benchmark", "jpeg_q100", "jpeg_q60"]
    table_row: str = Field(min_length=1)
    table_col: str = Field(min_length=1)
    map_pct: float = Field(ge=0, le=100)


def load_rows():
    with (KB / "processed" / "units.jsonl").open(encoding="utf-8") as f:
        pages = {u["unit_id"]: u for u in map(json.loads, f) if "page" in u}

    rows = []
    seen = set()
    with (KB / "experiments.csv").open(encoding="utf-8-sig", newline="") as f:
        for line_no, raw in enumerate(csv.DictReader(f), start=2):
            item = Experiment.model_validate(raw)
            page = pages.get(item.unit_id)
            if not page or page["source_version"] != item.source_version:
                raise ValueError(f"第 {line_no} 行的来源缺失或版本变化，请核对论文")

            coord = [
                item.unit_id, item.source_version, item.table_no,
                item.table_row, item.table_col,
            ]
            exp_id = sha256(json.dumps(coord).encode()).hexdigest()
            if exp_id in seen:
                raise ValueError(f"第 {line_no} 行重复引用同一个表格单元格")
            seen.add(exp_id)
            rows.append({
                **item.model_dump(),
                "exp_id": exp_id,
                "paper_id": page["source_id"] + ":" + item.source_version,
                "source_id": page["source_id"],
                "title": page["title"],
                "url": page["url"],
                "page": page["page"],
            })

    if not rows:
        raise ValueError("没有可导入的实验")
    return rows
