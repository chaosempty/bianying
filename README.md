# 辨影 · AI 图片与视频检测助手

上传一张图片或一段短视频，选择专项检测器，围绕同一份报告追问。辨影把**本次样本的分数、论文的实验指标、可回查的原文**分开展示。分数未经目标场景校准，不能单独证明真伪。

[环境与模型准备](docs/setup.md) · [核心版验收记录](docs/day24-acceptance.md) · [三分钟面试演示](docs/demo.md) · [故障与性能](docs/day23-verification.md)

![D3 与 AIGVDet 对照同一视频，分别显示原始分数、方向、实际采样时间与局限](docs/assets/video.png)

## 在已配置的 Windows 电脑上运行

从项目根目录打开 Anaconda Prompt。初次安装请先读 [setup.md](docs/setup.md)。本机可单独双击 `启动辨影.bat` 做媒体检测。完整的研究问答还需要数据库和云端模型密钥。

~~~bat
conda activate bianying
set "PY=%CONDA_PREFIX%\python.exe"
docker compose config --quiet
docker compose up -d
docker compose ps
docker compose exec -T redis redis-cli ping
"%PY%" -m scripts.check_evidence
"%PY%" -u scripts\start_dev.py
~~~

首次启动请等数据库就绪再做核验。如果暂时连不上，等待几十秒后重新执行 `scripts.check_evidence` 那一行。最后一行和双击启动器二选一，会启动 FastAPI、独立视频 Worker 和 Vite。打开 [网页](http://127.0.0.1:3000) 或 [接口文档](http://127.0.0.1:8000/docs)。停止时等任务结束，在启动器窗口按回车，再执行 `docker compose stop`。

1. 注册演示账号，选择「视频检测」→「双模型对比」，提交短 MP4。完成后点击时间戳跳转到实际采样点。
2. 展开「检测报告对照」，选同一文件的两份结果。系统检查文件指纹、模型、方向和参考分界。缺少有效阈值时保留不确定结论。
3. 在「报告问答」新建会话，选择 **D3 报告** 并点击「绑定」。报告对照与会话绑定互相独立。
4. 选择「GenVideo 基准对照」，问「我的分数说明什么？D3 和 AIGVDet 的 mAP 相差多少？」打开表格引用，与 `scripts.check_evidence` 输出的两个片段一起核对。切到「JPEG q=60」后没有同条件记录时应停止计算差值。

## 一次请求经过哪些组件

~~~mermaid
flowchart LR
    Web[Vue + TypeScript] -->|HTTP / SSE| API[FastAPI]
    API -->|图片| Image[CNNDetection / UniversalFakeDetect]
    API -->|任务、报告、对话、偏好| DB[(SQLite)]
    Worker[视频 Worker] -->|领取与回写| DB
    Worker --> Video[D3 / AIGVDet]
    API -->|近期上下文| Cache[(Redis)]
    API -->|研究问答| Graph[LangGraph]
    Graph --> Report[本人报告助手]
    Graph --> Lookup[资料查询]
    Lookup -->|MCP stdio| Tools[compare_d3 / search_d3]
    Tools --> Neo[(Neo4j)]
    Tools --> Vec[(Milvus)]
    Lookup --> Paper[文献助手]
    Paper --> Merge[合并答案与来源]
    Report --> Merge
~~~

- FastAPI 校验身份和报告归属，LangGraph 在研究模式并行处理本人报告和资料，等待两个分支后合并。普通聊天走独立路径。
- `compare_d3` 查同条件实验，按论文、页单元和版本从 Milvus 取回原文，用字符区间核对两行数据。`search_d3` 使用 E5 找方法背景候选。候选片段不替代实验表格。
- 云端模型需要自己配置密钥。问题、部分历史、报告字段或候选文字会进入模型上下文。仅用有权处理的非敏感样本演示。无密钥也能做本地检测、报告对照和命令行原文核验。

## 回归检查

~~~bat
"%PY%" -m pytest tests -q
"%PY%" -m app.review_demo
"%PY%" -m app.agents.knowledge_client benchmark
~~~

第一条使用隔离数据库，第二条使用构造的分歧样例，第三条连接本机知识库。当前版本面向本地演示，未分发第三方源码、权重、论文、凭据和用户数据库，未验证公网部署。
