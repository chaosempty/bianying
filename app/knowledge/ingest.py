import json
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from markdown_it import MarkdownIt
from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "data" / "knowledge"


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(pattern=r"^[a-z0-9_]+$")
    model: str
    title: str
    path: str
    url: str = Field(pattern=r"^https://")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "").replace("\u00a0", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()

def parse_pdf(data: bytes):
    reader = PdfReader(BytesIO(data))
    for page_no, page in enumerate(reader.pages, start=1):
        text = clean(page.extract_text() or "")
        if not text:
            raise ValueError(f"第 {page_no} 页没有可提取的文字，请检查扫描件或空白页")
        yield {"page": page_no, "text": text}

def parse_markdown(data: bytes):
    raw = data.decode("utf-8-sig")
    lines = raw.splitlines()
    tokens = MarkdownIt().parse(raw)
    headings = []

    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.map:
            start = token.map[0]
            title = tokens[i + 1].content.strip()
            headings.append((start, title))

    if not headings or headings[0][0] > 0:
        headings.insert(0, (0, "正文"))

    for index, (start, title) in enumerate(headings):
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        text = clean("\n".join(lines[start:end]))
        if text:
            yield {
                "section": title,
                "line_start": start + 1,
                "line_end": end,
                "text": text,
            }

class DocumentLoader:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def load(self, source: Source):
        path = (self.root / source.path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("文件路径超出项目目录")

        data = path.read_bytes()
        version = sha256(data).hexdigest()
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            parts = parse_pdf(data)
        elif suffix == ".md":
            parts = parse_markdown(data)
        else:
            raise ValueError(f"暂不支持 {suffix}")

        count = 0
        for part in parts:
            if "page" in part:
                location = f"p{part['page']}"
            else:
                location = f"l{part['line_start']}"

            count += 1
            yield {
                **source.model_dump(),
                "source_version": version,
                "unit_id": f"{source.source_id}:{location}",
                **part,
            }
        if count == 0:
            raise ValueError("没有解析到内容")


def main():
    manifest = KB / "sources.json"
    items = json.loads(manifest.read_text(encoding="utf-8-sig"))
    sources = [Source.model_validate(item) for item in items]
    ids = [s.source_id for s in sources]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("清单为空或 source_id 重复")

    loader = DocumentLoader(ROOT)
    output = KB / "processed" / "units.jsonl"
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp")
    total = 0

    with temp.open("w", encoding="utf-8", newline="\n") as f:
        for source in sources:
            print("解析", source.source_id, source.path)
            count = 0
            for unit in loader.load(source):
                f.write(json.dumps(unit, ensure_ascii=False) + "\n")
                count += 1
            print("  记录数", count)
            total += count

    temp.replace(output)
    print(f"{len(ids)} 份资料，{total} 条记录，输出到 {output}")


if __name__ == "__main__":
    main()
