# 第 24 天 · 辨影核心版验收

**结论**　四个检测器、视频重试、短期记忆恢复、账号隔离、图谱与向量联合查证在本机通过。没有实测云端生成、真实模型分歧或全新电脑部署。云端失败后仍可手动查看已有报告，尚无自动本地大模型回退。

## 验收环境和方法

Windows 机器使用 Conda `bianying`，Python 3.11.18，CPU 推理。网页测试在独立的无头 Chrome 和临时 SQLite 中运行。测试进程把构建产物与 FastAPI 放在同一个本地地址，通过 HTTP 访问真实路由，使用测试账号和独立 Worker。测试代码未改动正式用户数据库。

另用临时项目副本和空数据库运行新版批处理启动器。它通过 Conda 激活环境，启动 API、视频 Worker 和 Vite。健康接口返回 200 且带请求 ID，网页返回 200，未登录经过 Vite 代理访问会话返回 401，按回车后启动器退出码为 0。

聊天测试只替换云端生成函数，保留会话读写、LangGraph、MCP 子进程、SSE、Redis、Neo4j、Milvus 和浏览器页面。截图中的「模拟回复」由测试替身生成。两家云端密钥为空，没有调用收费 API。真实云端回答质量和两家服务的切换仍需另测。

## 1　检测与任务恢复

| 输入 | 实测结果 | 解释 |
|---|---|---|
| fake.png，网页上传 | CNNDetection 0.9986，UniversalFakeDetect 0.999855 | 同一文件，两路同在参考线的合成侧，agree |
| real.png，本地服务调用 | CNNDetection 0.0000，UniversalFakeDetect 0.000613 | 同一文件，两路同在参考线的真实侧，agree |
| flower.mp4，D3 | 原始分 1.5564，16 帧，最后 1.875 秒 | 越低越偏向合成。无可用的单视频阈值 |
| flower.mp4，AIGVDet | 原始分 0.1185，8 帧，最后 1.75 秒 | 越高越偏向合成。双视频报告对照结果为 insufficient |

网页点击两个末尾时间按钮后读取播放器位置，分别为 1.875 和 1.75 秒。D3 按钮将 1.875 四舍五入显示为 1.88 秒。时间是采样点，不能据此声称整段视频都经过检测。样本名称不构成真伪标注。

**实测中断**　单独提交 AIGVDet 任务，确认 running 后停止该测试 Worker，再启动新 Worker。查询得到 failed 和「Worker 中断，可尝试重新排队」。对同一 job_id 调用重试接口，最终 succeeded，attempts 为 2。第 3 次失败后拒绝重试由自动化测试覆盖。

**分歧边界**　两份实测图片都未触发分歧。运行 `python -m app.review_demo`，构造同一文件的 0.92 和 0.12，返回 disagree，最终判定仍是 uncertain。不能将此用例描述为真实冲突样本。

[双模型页面截图](assets/video.png) · [历史性能记录](day23-verification.md)

## 2　报告、检索和来源

在网页中生成并绑定 D3 报告，选择 GenVideo 基准对照。`compare_d3` 先查 Neo4j，按论文、版本和单元筛选 Milvus 片段，核对本地解析表格和字符覆盖范围。查回 [D3 论文第 5 页表 1](https://openaccess.thecvf.com/content/ICCV2025/papers/Zheng_D3_Training-Free_AI-Generated_Video_Detection_Using_Second-Order_Features_ICCV_2025_paper.pdf#page=5) 的 mAP 列。

| 行 | mAP | 实际命中的向量库片段 |
|---|---:|---|
| Our D3 | 98.46% | `d3_paper:p5_t320` |
| AIGVDet [10] | 70.46% | `d3_paper:p5_t160` |

差值 +28.00 个百分点。`search_d3` 另外检索方法背景候选，二者在网页分开显示。刷新后仍能看到已绑定的报告、表格链接和两个原文编号。切换 JPEG q=60 后显示证据不足，未套用上轮差值。缺段、文本被替换、版本不符、列值或差值错误的拒答路径通过自动化测试。

![真实实验比对、绑定报告与模拟文字回复](assets/evidence.png)

## 3　故障、记忆与访问控制

| 场景 | 结果与证据边界 |
|---|---|
| Redis 停机 | 首轮写入代号，确认 Redis 有缓存。停 Redis，刷新同一会话后追问，测试替身检查收到的历史中含有「蓝鲸七号」。重启 Redis 再追问，缓存重新写入。 |
| 长期偏好 | 网页同源 API 验证写入、读取、删除。pytest 还核对新会话提示词在删除前后是否包含简洁规则。没有测试云端遵循程度。 |
| 账号隔离 | 独立浏览器上下文的 B 读取 A 会话返回 404。B 看不到 A 的个人偏好。 |
| 单库停机 | 停 Neo4j 后，MCP 对照工具返回 unavailable，语义检索仍为 ok。恢复后两路均 ok。向量库超时、双路失败另有隔离测试。 |
| SSE 断流 | 模拟云端首段后断开。HTTP 200，最终事件为 error，无 done，未把半轮写入历史。 |
| Milvus 冷启动 | 旧配置复现退出 134，日志出现 etcdserver: leader changed。已备份原卷，改为独立 etcd 通过健康检查后再启动 Milvus。首次启动和再次启动均找回两条原文，未重建索引。 |
| 关闭服务 | 一次 Neo4j 停机演练出现退出 137。重启后查询成功。最终给 Neo4j 120 秒停止窗口，四个服务最终退出码均为 0。 |

[会话恢复截图](assets/memory.png) · [容器与原卷说明](setup.md)

## 4　复测

在 Anaconda Prompt 从项目根目录运行。前四条不需要云端 API。Docker 部分复用已有数据卷。测试与实际服务先后运行，降低内存峰值。

~~~bat
conda activate bianying
set "PY=%CONDA_PREFIX%\python.exe"
"%PY%" -m pytest tests -q --durations=5
"%PY%" -m app.review_demo
"%PY%" -m app.knowledge.check
npm.cmd --prefix frontend --cache ".downloads\npm-cache" run build
docker compose up -d
docker compose exec -T redis redis-cli ping
"%PY%" -m scripts.check_evidence
"%PY%" -m app.agents.knowledge_client benchmark
"%PY%" -m app.agents.knowledge_client jpeg_q60
~~~

本机回归结果为 **25 passed，5 subtests passed**，前端类型检查和构建通过，pip check 无依赖冲突。手工复查使用 [三分钟演示](demo.md)。全新安装、真实云端生成、自动本地大模型回退和公开发布不计入本次通过项。
