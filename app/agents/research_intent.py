"""只把明确、受支持的实验条件交给核验流程。"""
import re
import unicodedata

from app.agents.knowledge_client import Condition

CLARIFY = "目前只能核对 GenVideo 的单个实验条件。请指定基准、JPEG Q60 或 JPEG Q100，其他条件暂时没有可核对的对照数据。"


def select_research(question: str) -> tuple[Condition | None, str]:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", question).casefold())
    if re.search(r"(?:不用|不要|无需)(?:查|检索|对照)?(?:论文|文献|图谱)", text):
        return None, ""
    # 裸数字和普通“质量”问题没有指定 JPEG 实验条件。
    levels = set(re.findall(
        r"(?:jpe?g[_-]?(?:质量)?|质量因子|质量系数|qf?)(?:为|是|=|:)?(\d+(?:\.\d+)?)", text
    ))
    base = re.search(r"基准|benchmark|未压缩|无压缩", text)
    paper = re.search(r"论文|图谱|文献|实验|评测|map|benchmark|基准", text)
    subject = re.search(r"d3|aigvdet|genvideo|视频检测|jpe?g|压缩", text)
    if not (levels or (paper and (subject or "报告" in text)) or
            ("genvideo" in text and re.search(r"对比|对照|比较|结果", text))):
        return None, ""
    if re.search(r"evalcrafter|videophy|vidprom|faceforensics|celeb-df|h\.?26[45]|webp|高斯|模糊", text):
        return None, CLARIFY
    if levels:
        if base or len(levels) != 1 or re.search(r"\d(?:/|、|和|与|或|到|-)\d", text):
            return None, CLARIFY
        if levels == {"60"}:
            return "jpeg_q60", ""
        if levels == {"100"}:
            return "jpeg_q100", ""
        return None, CLARIFY
    if re.search(r"jpe?g|质量因子", text) or ("压缩" in text and not base):
        return None, CLARIFY
    return "benchmark", ""
