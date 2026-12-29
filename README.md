# 辨影 · AI 图片与视频检测助手

登录后直接提问，或上传图片和 MP4，让对话模型选择本地检测器。视频检测在后台运行，结果自动显示在原消息下方。「更多」中保留手动检测和论文研究。辨影把**本次样本的分数、论文的实验指标、可回查的原文**分开展示。分数未经目标场景校准，不能单独证明真伪。

**[观看 36 秒操作实录 · MP4](docs/assets/day33-demo.mp4?raw=true)**　从上传到切换会话，再回到原消息查看 D3 与 AIGVDet 的结果。实录使用独立账号和本地样例，DeepSeek 选择工具，两个模型在本机推理。等待时间已压缩，片长不代表检测耗时。

[环境与模型准备](docs/setup.md) · [评测与复跑](docs/day34-evaluation.md) · [三分钟演示与面试手册](docs/day35-interview.md) · [技术复盘](docs/video-workflow.md) · [贡献说明](CONTRIBUTING.md)

### 版本验收

| 关注点 | 本次结果 | 如何核对 |
| --- | --- | --- |
| 回归 | 本地 143 项通过，其中 5 项是额外开启的真实依赖联调 | [GitHub Actions](https://github.com/chaosempty/bianying/actions/workflows/ci.yml) 运行无密钥测试与前端构建 |
| 工具选择 | 10 道独立问题有 9 道工具名和参数均正确 | [题集](eval/cases.json)中第 4 题漏调补图工具 |
| 论文检索 | 同一篇论文的 10 道题上，向量与混合检索的 Recall@3 分别为 0.80 和 0.90 | [逐题记录](eval/baseline.json)保留了召回页码 |
| 视频与研究 | 一次本机联调 4.828 秒收到提交回执，44.219 秒观察到最终解读 | [时间线](docs/day34-evaluation.md)区分了提交、检测和解读 |

这些数字反映固定题集和本机运行表现。判断媒体真伪还需要独立标注、校准与误判评估。

![D3 与 AIGVDet 对照同一视频，分别显示原始分数、方向、实际采样时间与局限](docs/assets/video.png)

## 在已配置的 Windows 电脑上运行

初次安装请先读 [setup.md](docs/setup.md)。环境配置好后，在项目根目录**双击其中一个入口**。如果已有启动窗口，请等视频任务完成后，在原窗口按回车退出再切换。

| 双击文件 | 适用场景 | 启动行为 |
|---|---|---|
| `启动辨影.bat` | 完整演示、Redis、论文和图谱查询 | 检查本机 Docker Desktop，必要时尝试启动。拉起或复用 Compose 服务，验证 etcd、Redis、Neo4j、Milvus 后启动应用。 |
| `启动辨影-轻量.bat` | 日常写代码、手动检测、普通聊天 | 跳过 Docker 管理。聊天中的图片、视频和报告工具需要已运行的 Redis。离线时从 SQLite 读取聊天历史。 |

两个入口都会启动 FastAPI、视频 Worker 和 Vite，自动打开 [网页](http://127.0.0.1:3000)。[接口文档](http://127.0.0.1:8000/docs) 在后端。等任务完成后，在启动窗口按回车退出。完整模式只停止本次拉起的容器，保留原先运行的容器、数据卷和 Docker Desktop。直接关窗口可能跳过清理。

需要从命令行启动时，在 Anaconda Prompt 进入项目根目录，选一条命令。去掉 `--no-browser` 可自动打开网页。

~~~bat
启动辨影.bat --no-browser
启动辨影-轻量.bat --no-browser
~~~

完整模式要求本机 Docker Desktop 的 `desktop-linux` 上下文。启动脚本检查连接，不自动下载模型、重建索引或更改 API Key。云端问答需单独配置密钥。若想核对原文，可在激活 bianying 的终端执行 `python -m scripts.check_evidence`。

## 第 27 天 · 在一个对话框里检测图片

双击完整启动入口，或在 Redis 已运行时使用轻量入口。在后端 `.env` 配置千问或 DeepSeek 的密钥，所选模型需支持流式工具调用。默认优先使用 `DEFAULT_MODEL`，其密钥为空时才选另一个已配置的模型。也可以在「更多」中指定对话模型。

1. 登录后直接问「什么是合成分数？」。第一条消息自动创建会话，Enter 发送，Shift + Enter 换行。
2. 拖入 `samples/fake.png`，输入「用两个模型交叉验证，解释各自的分数」。也可点回形针选图或在输入框内粘贴截图。每次一张 JPG 或 PNG，最多 10 MiB。仅发图片时使用默认检测问题。
3. 查看回答上方的检测器与分数。继续问「刚才用了哪些模型？」，无需再传图片。刷新页面后可查看保存在该会话中的分数卡片。

对话入口为 `POST /conversations/{conversation_id}/chat/assistant`。模型根据附件和问题选择工具，后端校验参数。同一轮内每个检测器最多运行一次。原图在本机处理，问题、部分历史、适用的记忆及检测数据可能发往所选云端模型。工具调用后会再请求模型解读结果。未配置密钥时可用「更多 → 手动检测」。

## 第 27.5 天 · 在对话中查询检测器规则

可以在普通聊天中问「D3 是分数越高越假吗？」。模型选择 `get_score_rule` 后，页面显示「正在查询模型分数规则」。D3 的合成信号随分数降低而增强，当前没有适用的单视频判定阈值。查询规则不会启动视觉模型，也不会新增检测报告。

在项目根目录的 Anaconda Prompt 中执行下面的检查。它们不需要 Docker 或云端密钥。

~~~bat
conda activate bianying
python -m app.tools.check
python -m pytest tests/test_assistant.py -q
~~~

第一条 Python 命令启动本机 MCP 子进程，发现三个工具并核对 D3 规则。第二条通过模拟云端响应测试聊天接口，其中分数规则集成用例实际连接本机 MCP。网页上的模型选择效果要用已配置的对话模型验证。

按调用顺序阅读 [聊天入口](app/agents/assistant.py)、[工具筛选与参数校验](app/tools/registry.py)、[MCP 客户端](app/tools/mcp_adapter.py) 和 [知识工具](app/agents/knowledge_server.py)。后端缓存工具说明，更新工具后重启后端。论文和图谱工具继续由研究流程核验来源。

## 第 29 天 · 对话中的媒体 MCP 工具

在 `.env` 设置 `REDIS_ENABLED=true` 和 `REDIS_PORT=16379`，使用完整启动入口。只需要 Redis 时也可以先运行 `docker compose up -d --wait redis`，再双击轻量入口。

1. 上传 `samples/fake.png`，要求「用两个模型交叉检测」。`detect_image` 在一个 stdio 会话里运行本地检测器，每个检测器最多运行一次。
2. 追问「刚才各是多少分」，让 `read_reports` 读取本会话已有结果。问「比较最近两份报告」，由 `compare_reports` 检查文件指纹、模型和分数依据。不同文件无法进行同图对照。
3. 未启用 Redis 或连接失败时，媒体请求会提示授权失败。普通聊天、规则查询和「更多」里的手动检测仍可独立使用。

[媒体客户端](app/tools/media_client.py) 在模型选好工具、整批参数通过校验后才申请[一次性授权](app/tools/media_grant.py)。Redis 键使用独立前缀 `bianying:v1:media-grant:`，用 `SET NX EX 60` 保存本轮上下文。[媒体服务](app/agents/media_server.py) 从子进程环境读取票据并用 `GETDEL` 兑换，60 秒只限制兑换时间。附件和报告归属由本地 SQLite 核验。票据、附件路径、原图和完整报告不作为工具参数传给云端。图片检测由主进程等解读完成后在同一事务中保存消息和报告。

默认测试无需 Redis。要验证真实 Redis、MCP 子进程和本机双模型，在项目根目录的 PowerShell 运行下面的命令。测试使用临时 SQLite 和模拟云端回答。

~~~powershell
conda activate bianying
$env:BIANYING_TEST_REDIS = "1"
$env:BIANYING_TEST_MODELS = "1"
try {
    python -m pytest tests/test_media.py tests/test_assistant.py -q
} finally {
    Remove-Item Env:BIANYING_TEST_REDIS, Env:BIANYING_TEST_MODELS -ErrorAction SilentlyContinue
}
~~~

## 第 30 天 · 对话视频任务

双击完整启动入口。在同一会话拖入 `samples/flower.mp4`，先说「只用 D3 检测」，再上传原视频说「用两个模型交叉检测」。第二次应新增一个、复用一个。再提交双模型则复用两个。单次支持一段 MP4，最大 100 MiB。

- [视频服务](app/services/chat_video.py) 按会话、文件 SHA-256、检测器去重。领取和推理由原视频 Worker 完成。SQLite 触发器在成功写回时把 `video-<job_id>` 关联到原会话。关掉页面后保持启动窗口运行即可。
- [任务卡](frontend/src/components/VideoStatus.vue) 挂载、切换会话、提交或重试时读取当前批次。排队或执行中每三秒查询一次 FastAPI，终态停止。等待领取只反映队列状态，不证明 Worker 离线。刷新可恢复，轮询不调用云端。
- 可以追问「视频进度如何」「解释视频检测结果」。云端只拿到工具公开的状态和判读数据。卡片展示最近一次提交的批次，旧报告仍关联在会话中。
- 若失败，单独发送「重试上个视频」。只重试最近一批中未满三次的失败任务。重传文件只复用既有结果。D3 没有适用的单视频阈值，不能根据原始分数判定真伪。

在已激活的 bianying 环境运行 `python -m pytest tests/test_chat_video.py tests/test_assistant.py -q`。启用 Redis 且两个视频模型权重就绪后，可以在 PowerShell 验证真实队列和推理。此用例使用临时数据库，模拟云端工具选择，运行本机 MCP、Worker 和两个视频模型。

~~~powershell
$env:BIANYING_TEST_VIDEO = "1"
try {
    python -m pytest tests/test_assistant.py::test_real_video_flow -q
} finally {
    Remove-Item Env:BIANYING_TEST_VIDEO -ErrorAction SilentlyContinue
}
~~~

## 第 31～32 天 · 自动研究与跨会话记忆

使用完整启动入口，保持「下次提问」为「自动问答」。当天演示需要已导入的本机论文、图谱和 E5 权重，生成回答需要已配置的云端模型。

1. 在「我的长期记忆」添加兴趣「摄影和相机镜头」。新建会话，问「结合我的爱好，用拍照片举个例子解释视频压缩」。换个账号复测，检查没有带入前一账号的记忆。
2. 在有 D3 视频报告的会话问「对照刚才的报告和 JPEG Q60 论文结果」。本地样例的表 6 缺少同条件的 AIGVDet 记录，应提示不能给出差值。再问「GenVideo 基准中 D3 和 AIGVDet 的 mAP 相差多少」，核对表 1 和片段引用。问「JPEG Q80 论文结果」应提示目前支持的条件。
3. 发送「忘掉摄影这条兴趣」。先取消，再发一次并确认。只按文字匹配一条生效记忆，多条匹配会要求补充。确认限原账号、原会话和原版本，五分钟有效，一次使用。删除命令不交给模型，不进入消息历史。已有聊天记录仍然保留，验证忘记效果时请开新会话。

[条件识别](app/agents/research_intent.py) 在文字问答和视频后台解读时按关键词及实验条件分流。支持 GenVideo 基准、JPEG Q60、JPEG Q100，一次核对一种。研究时 [LangGraph](app/agents/research.py) 并行处理本人 D3 报告和知识查询。[MCP 客户端](app/agents/knowledge_client.py) 只发送条件和固定主题检索词，资料来自本地知识库。云端生成报告说明和方法解读时可使用召回的背景，表格数字和差值由后端核验后呈现。

[记忆索引](app/services/memory_index.py) 默认开启。普通文字问答及自动研究按账号取最相近的 3 条，查询使用问题前 160 个字符。首次使用时加载本地 E5 并按需同步。Milvus 独立集合 `bianying_memory_e5_v1` 只存向量、账号标识、条目 ID、版本和主键，原文从 SQLite 回读并复核。删除提交后尝试清除向量，离线时下次在线召回再同步。索引不可用或在 `.env` 设置 `MEMORY_VECTOR_ENABLED=false` 并重启时，回退到 SQLite 的顺序选取。关闭向量检索仍会使用已保存的记忆。

可在项目根目录的 Anaconda Prompt 中运行专项测试。第一条不需要服务，后两条启用真实本机知识库联调，临时账号的向量会在测试结束时清理。两种方式都用模拟云端回答。

~~~bat
python -m pytest -q tests/test_research_memory.py
set BIANYING_TEST_RESEARCH=1
python -m pytest -q tests/test_research_memory.py::test_real_research_and_memory
set BIANYING_TEST_RESEARCH=
~~~

## 第 33～34 天 · 主对话状态图与上下文预算

完整启动后保持「自动问答」，使用下面三个动作观察主图的实际路径。

1. 问「什么是合成分数？」。模型可以直接结束，不需要执行工具。
2. 在已有视频报告的会话问「先读取我最近的报告，再查对应模型的分数方向和阈值」。模型可以在拿到报告后继续查询。工具也可能在同一批返回，实际选择由模型决定。聊天页会在本轮回答下方显示工具批次和调用次数。
3. 连续问答超过 3 轮，再追问「我前面问过哪些方向？」。超过最近消息窗口后，服务端从当前会话的早期问题中保留至多 4 条摘录，每条最多 56 个正文字符。发生裁剪时，回答下方显示第一次裁剪前后的估算量。这些运行数据不写入历史，刷新后不再显示。

入口为 [FastAPI 流式路由](app/routers/conversations.py)，新主图见 [chat_graph.py](app/agents/chat_graph.py)。明显的删除请求仍由后端处理，确认票据不发送给模型。普通问题进入模型节点，工具节点整批校验后才执行。新图片只允许一批检测，视频提交与重试执行一次后直接结束。明确的论文条件进入已有研究子图。手动研究和旧版接口继续兼容。

[ContextBuilder](app/agents/context_builder.py) 在每次模型请求前计入系统指令、问题、背景、历史、工具描述和工具返回。默认总预算为 8192，预留 `LLM_MAX_TOKENS=512` 后输入估算上限为 7680。中英文混合估算与云端实际计费会有差异。先将最旧的完整轮次压缩成问题摘录，必要时舍弃摘录和动态画像。本轮问题和工具调用、返回成组保留。如果仍然超出预算，停止生成并提示调整。研究分支按完整片段取舍，引用只保留实际提供的片段。上传新附件不附带旧消息及动态画像。

可在项目根目录的 `.env` 覆盖以下默认值，改后重启后端即可。无需新增依赖。

~~~dotenv
CONTEXT_TOKEN_BUDGET=8192
AGENT_MAX_TOOL_ROUNDS=2
~~~

默认最多 2 批，每批最多 2 个调用。最后一次生成关闭工具，违规调用会报错。各请求使用独立的 LangGraph 内存检查点，完成或失败时释放。只有图成功结束才调用一次 `save_turn`，视频队列仍由自身的事务和去重逻辑管理。

在项目根目录激活 bianying 环境，运行 `python -m pytest -q tests/test_chat_graph.py` 可离线验证两批工具调用、超限、历史裁剪、研究引用和只写入一次。需要逐次查看估算时，在浏览器网络面板查看自动聊天 SSE 的 `done.agent.budgets`。该字段仅统计主图模型节点，研究子图独立使用预算。

## 加速计划第 33 天 · 视频后台解读（原第 35～36 天）

上传 MP4，发送「用 D3 和 AIGVDet 双模型检测，只看分数」。看到回执后点「新对话」，再从「历史对话」回到原会话。保持启动窗口运行，结果会自动出现在回执下。相同会话内重复提交同一文件、模型组合和问题时，保留原回执下的解读。

| 提问方式 | 检测完成后的处理 |
| --- | --- |
| 只看分数 | 展示本地核验的分数、方向和限制，不追加云端生成请求 |
| 解释结果 | 把问题和必要的检测依据交给所选对话模型 |
| 解释并查 GenVideo 基准论文 | 调用研究子图核对来源，缺少适用依据时保留不确定性 |

[任务表](app/services/video_followup.py) 按请求固定任务清单，等回执和问题提交后才激活。Worker 等所有相关检测都结束，再调用 [LangGraph Supervisor](app/agents/video_supervisor.py)。等待期为一小时，等待时可确认取消自动解读，检测继续。重启时可恢复中断的解读，未保存的模型输出可能重新生成。检测本身若中断，仍需确认后发送「重试上个视频」。当前单 Worker 等待云端生成时，后续视频会排队。

[分步教程](docs/day33.md) · [回归测试](tests/test_day33.py) · 离线运行 `python -m pytest -q tests/test_day33.py`

## 视频和论文演示

1. 打开「更多 → 手动检测 → 视频检测」，选择双模型对比，提交短 MP4。完成后点击时间戳跳转到实际采样点。
2. 展开「检测报告对照」，选同一文件的两份结果。系统检查文件指纹、模型、方向和参考分界。缺少有效阈值时保留不确定结论。
3. 在「更多 → 关联已有报告」中选择 **D3 报告** 并点击「关联到对话」。报告对照与会话关联互相独立。
4. 在「更多 → 下次提问」选择「GenVideo 基准」，返回对话问「我的分数说明什么？D3 和 AIGVDet 的 mAP 相差多少？」打开表格引用，与 `scripts.check_evidence` 输出的两个片段一起核对。切到「JPEG Q60」后没有同条件记录时应停止计算差值。

## 一次请求经过哪些组件

~~~mermaid
flowchart LR
    Web[Vue + TypeScript] -->|HTTP / SSE| API[FastAPI]
    API -->|手动检测| Image[CNNDetection / UniversalFakeDetect]
    API -->|自动问答| Main[LangGraph 主图]
    Main --> Context[上下文预算]
    Context --> Model[对话模型]
    Model -->|选择工具| Gate[整批校验与调用上限]
    Gate -->|MCP stdio| Media[媒体工具]
    Media -->|工具结果| Context
    Main -->|研究问题| Graph
    Media --> Image
    Media -->|视频任务与会话绑定| DB
    Media -->|读取会话报告| DB
    Media -->|GETDEL 兑换票据| Cache
    API -->|任务、报告、对话、偏好| DB[(SQLite)]
    Worker[视频 Worker] -->|领取与回写| DB
    Worker --> Video[D3 / AIGVDet]
    Worker -->|检测任务全部结束| Supervisor[视频解读 Supervisor]
    Supervisor -->|仅检测| Summary[本地分数和局限]
    Supervisor -->|请求解释| Explain[分数解释]
    Supervisor -->|核对论文| Graph
    Summary --> DB
    Explain --> DB
    Merge -->|视频解读按回执保存| DB
    Web -->|只读查询回执解读| API
    API -->|近期上下文、临时票据| Cache[(Redis)]
    API -->|手动研究| Graph[研究子图]
    Graph --> Report[本人报告助手]
    Graph --> Lookup[资料查询]
    Lookup -->|MCP stdio| Tools[compare_d3 / search_d3]
    Tools --> Neo[(Neo4j)]
    Tools --> Vec[(Milvus)]
    Lookup --> Paper[文献助手]
    Paper --> Merge[合并答案与来源]
    Report --> Merge
~~~

- FastAPI 校验身份和报告归属。自动问答由主图分流，研究子图并行处理本人报告和资料，等待两个分支后合并。
- `compare_d3` 查同条件实验，按论文、页单元和版本从 Milvus 取回原文，用字符区间核对两行数据。`search_d3` 使用 E5 找方法背景候选。候选片段不替代实验表格。
- 云端模型需要自己配置密钥。问题、部分历史、报告字段或候选文字会进入模型上下文。仅用有权处理的非敏感样本演示。无密钥也能做本地检测、报告对照和命令行原文核验。

## 第 25 天 · 跨会话长期记忆

登录后展开「更多 → 我的长期记忆」，可以手动填写个人信息，每条最多 80 字。手动管理不需要密钥或 Docker。第 26 天加入了技能、项目和多条兴趣，详见下文。

1. 新建会话，选择「普通聊天」和已配置密钥的模型，输入「记住：我正在准备算法工程师面试」。
2. 点击「预览记忆」。网页把冒号后的文字发给所选模型，不会走普通聊天或写入历史。核对类别和内容，选择取消、编辑或确认保存。
3. 确认后新建会话，问「能结合我的学习目标举个例子吗？」。普通文字问答与自动研究会把选中的画像发给所选云端模型。上传附件和手动研究分支不读取动态画像，原有固定偏好继续独立使用。
4. 编辑已有条目时确认后会替换原值。删除后不再读取该项，已有的聊天记录仍然保留。请勿填写敏感信息。

接口见 [Swagger 用户画像](http://127.0.0.1:8000/docs)。预览使用 `POST /me/memories/preview`，查询使用 `GET /me/memories`。对 `/me/memories/{field}` 发送 PUT 或 DELETE 可更新或删除自己的条目。保存请求必须带布尔值 `confirmed: true`。可单独运行 `python -m pytest tests/test_memories.py -q`，测试使用临时数据库和模拟模型。

## 第 25.5 天 · 主动记忆

重新启动后端，登录并展开「更多 → 我的长期记忆」。主动记忆按账号设置，默认关闭。轻量启动即可，数据保存在本机 SQLite，首次启动自动建表。

| 模式 | 新记忆 | 与现有值冲突 |
| --- | --- | --- |
| 关闭 | 不主动提取，仍可手动填写或用「记住：」预览 | 保留原值 |
| 提取后由我确认 | 点「采纳建议」后才进入画像 | 对照新旧内容，确认替换或忽略 |
| 自动保存新项 | 新条目直接保存，可编辑或删除 | 同样需要确认替换 |

1. 选「提取后由我确认」，新建普通聊天，选已配置密钥的模型，发送「我正在准备 AI Agent 开发岗面试，能给我出一道练习题吗？」。
2. 回答结束后，后台会尝试提取。若出现「1 条待确认」，展开查看。点「采纳建议」后新建会话，问「能根据我的学习目标出一道题吗？」。判断是否保存以面板中的记录为准。
3. 试着改口「我现在的学习目标是通过数据库工程师考试」。如果识别为同一类别，点「忽略」会保留原记录。重复的文字不会生成新建议。

开启后，只处理新提交且成功保存的普通文字问答。包含「我」或英文 I、my 的消息会先在本地筛选，遇到常见的密码、联系方式或「不要记住」等表达会跳过提取。通过筛选的本轮用户原话会单独再发给所选云端模型，可能产生额外费用。提取请求不带聊天历史、助手回答和检测报告。筛选无法保证识别所有敏感信息，普通聊天本身仍然会发送给模型。

待确认建议单独保存在本地，不参与跨会话问答。切换模式会清空建议并阻止在途结果写入，已保存的画像仍会用于普通问答。删除画像不会清除聊天历史。后台提取失败或服务中断时不会自动补跑。

通过 `GET /me/memories/proactive` 查看模式、画像、候选和处理状态。对同一路径发送 PUT 设置 `{"mode":"review"}`、`{"mode":"auto"}` 或 `{"mode":"off"}`。对 `POST /me/memories/suggestions/{id}` 发送 `{"accept":true}` 采纳或 `{"accept":false}` 忽略。可运行 `python -m pytest tests/test_proactive_memory.py -q` 离线验证。

## 第 26 天 · 批量记忆与逐条管理

重启后端并刷新网页。第一次启动时，系统在同一事务中导入旧画像和待确认建议，迁移标记防止重复导入。旧表保留为升级前的副本，后续操作只修改新表。轻量模式即可验证。

1. 在「我的长期记忆」选择「提取后由我确认」。普通聊天发送「我是计算机专业大三学生，喜欢视频取证和 AI Agent，目标是准备后端面试」。每次后台调用最多提取 5 项，真实模型可能省略或放弃提取。「记住：」仍为单项预览。
2. 分别采纳两条兴趣，忽略其他建议。编辑或删除其中一条，刷新后检查另一条仍在。兴趣、技能、项目允许多条，背景和主要目标各保留一条。已有背景或目标冲突时始终要确认，单轮出现多个不同背景或目标时跳过冲突类别。
3. 第 31～32 天接入语义召回后，原有排序用于离线回退。最多携带 10 条已生效记忆，优先保留背景和目标，剩余按最近更新排序。去重处理大小写、全半角、空白和部分句末标点。

通过 `GET /me/memories/proactive` 获取 `items` 和 `suggestions`，按建议的 `id` 逐条确认。`GET /me/memories/items` 列出全部条目。新增使用 `POST /me/memories/items`，请求体如 `{"field":"skill","value":"Python","confirmed":true}`。编辑和删除使用 `PUT` 或 `DELETE /me/memories/items/{memory_id}`，请求体带 `confirmed: true` 和最新 `version`，编辑时另带 `value`。旧的三字段查询只返回各类最新一条，旧接口操作多条兴趣时返回 409。

查看[开发教程](docs/day26-memory.md)。运行 `python -m pytest tests/test_memory_batch.py -q` 可用临时库和模拟模型复现以上核心流程。

## 加速计划第 34～35 天 · 评测和工程验收

完整步骤见[评测报告](docs/day34-evaluation.md)和[工程验收](docs/day35-interview.md)。从仓库根目录激活 Conda 环境后可运行以下不调用收费 API 的命令。

~~~bat
conda activate bianying
python -m pytest -q
python -m scripts.evaluate
npm.cmd --prefix frontend --cache ".downloads\npm-cache" run build
~~~

- [请求保护](app/core/limits.py) 默认按来源地址限制注册与登录合计每分钟 20 次，按账号限制已认证的写操作每分钟 45 次。超限返回 429 和 Retry-After。读状态不占写请求额度。计数保存在单进程内，重启后重新计算。
- 前端为每次流式发送生成 Idempotency-Key。同一账号和会话 24 小时内复用同一键返回 409。键在推理前登记，失败后也会保留。先刷新核对历史，再决定是否作为新请求发送。新点击生成新键，视频复用由独立的任务去重逻辑处理。
- [运行指标](app/core/telemetry.py) 以请求 ID 关联模型、工具、Worker 与回写。缺失的用量或单价保留为未知。示例配置见 [.env.example](.env.example)。
- 研究流程核对本地原文版本、页码、链接、偏移及内容，筛除部分可疑指令。文献助手没有工具执行权限。过滤规则不能覆盖全部提示注入形式。

## 历史版本复查

~~~bat
python -m pytest tests -q
python -m app.review_demo
python -m app.agents.knowledge_client benchmark
~~~

第一条使用隔离数据库，第二条使用构造的分歧样例，第三条连接本机知识库。当前版本面向本地演示，未分发第三方源码、权重、论文、凭据和用户数据库，未验证公网部署。
