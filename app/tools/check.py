"""运行 python -m app.tools.check，真实连接本机服务，无需调用云端模型。"""
import json

from app.tools.mcp_adapter import execute_mcp, get_mcp_tools


def main():
    tools = get_mcp_tools()
    names = {tool["function"]["name"] for tool in tools}
    print("MCP 服务已发现", ", ".join(sorted(names)))
    missing = {"get_score_rule", "compare_d3", "search_d3"} - names
    if missing:
        raise RuntimeError(f"缺少工具 {sorted(missing)}")

    result = execute_mcp("get_score_rule", {"model": "D3"})
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if (result.get("status") != "ok" or result.get("model") != "D3"
            or result.get("direction") != "lower_more_synthetic" or result["threshold"] is not None):
        raise RuntimeError("D3 分数规则与当前预期不符")
    print("D3 规则验证通过，分数越低合成信号越强，当前无单视频判定阈值。")


if __name__ == "__main__":
    main()
