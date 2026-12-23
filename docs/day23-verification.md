# 辨影 · 第 23 天验收记录

本次在 Windows 的 bianying 环境运行，Python 3.11.18、pytest 9.2.0、psutil 7.2.2。全量结果为 **16 passed，5 subtests passed**。pytest 报告耗时 4.31 秒，包含已有的聊天与报告用例。

## 如何复跑

在 Anaconda Prompt 进入 bianying-learning 根目录后运行以下命令。最后一条会用本地模型处理 samples 中的两个文件。

```bat
conda activate bianying
python -m pytest tests/test_failures.py -v -x --tb=short
python -m pytest tests -q --durations=5
python -m app.measure
```

如果当前终端找不到 python，可用 `"%CONDA_PREFIX%\python.exe"` 替换命令中的 python。测试入口限定在 tests，测试数据库和上传目录由 pytest 临时创建。无需启动常驻 Worker、Docker 或付费模型。

## 故障处理

| 场景 | 实测结果 | tests/test_failures.py 中的用例 |
| --- | --- | --- |
| 视频任务中断 | 运行中拒绝重试，中断恢复后允许重排，第三次失败后再重试返回 409 | test_interrupted_worker_and_retry_limit |
| 跨账号访问 | 其他用户得到 404，工作流未启动 | test_other_account_cannot_start_graph |
| 短期记忆恢复 | offline 时读取 SQLite，stale 时回填，hit 时消息与 SQLite 一致 | test_memory_recovers_after_outage |
| 模型中途断开 | 收到部分文字后以 error 结束，无 done，历史为空 | test_stream_failure_has_no_partial_history |
| 图谱不可用 | 保留文献候选，没有表格和差值 | test_research_degrades[compare_d3] |
| 向量检索不可用 | 保留表格差值，没有文献片段 | test_research_degrades[search_d3] |
| 两路检索均不可用 | 明确告知依据不足，来源列表为空 | test_research_degrades[both] |

使用真实 FastAPI、SQLite 和 LangGraph 工作流。用替身控制 Redis、MCP 返回和模型响应。视频测试直接调用队列恢复函数，未终止真实 Worker。以上结果验证故障处理逻辑，外部服务自身的启动、重连与真实网络延迟仍需独立测试。

## HTTP 与 SSE 核对

另用临时 Uvicorn 回环服务和隔离账号发送 8 次 HTTP 请求，核对 X-Request-ID 与日志中的 request_id 一致。下表来自同一会话的两次请求，模型输出为本地模拟。日志中未出现测试密码、查询参数标记、会话编号、用户问题或回答内容。

| 请求 | 状态 | stream_result | body_complete | 之后历史消息数 |
| --- | --- | --- | --- | ---: |
| 模型在首段后抛出连接异常 | 200 | error | true | 0 |
| 再次请求正常完成 | 200 | done | true | 2 |

HTTP 200 只说明响应已经开始。排障时先按请求编号定位对应日志，再检查 stream_result 和历史记录。body_complete 表示服务端发出了最后一块响应体，不能证明客户端成功展示。

## 单次性能记录

原始数据保存在本机 `data/day23-measure.jsonl`，该目录被 Git 忽略。采样前系统可用内存约 1,989.3 MiB。按表中顺序在同一 Python 进程执行一次，未做并发压测。

| 场景 | 耗时 | 进程树起始 RSS | 采样峰值 RSS | 采样点 | 同期整机 CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| CNNDetection，fake.png | 11,050.9 ms | 378.2 MiB | 1,062.8 MiB | 103 | 30.9% |
| D3，flower.mp4 | 1,221.5 ms | 378.4 MiB | 617.0 MiB | 13 | 50.2% |
| LangGraph，模拟检索和生成 | 21.8 ms | 617.1 MiB | 617.3 MiB | 2 | 时长过短，未报告 |

CNNDetection 包含 Python 子进程启动和加载权重。D3 包含抽帧、推理与文件指纹计算。每约 100 ms 采样一次内存，另记录首尾两点。短峰值可能漏采，进程间共享内存可能被重复计入。整机 CPU 包括其他应用。图工作流的 21.8 ms 不含云端推理和真实知识库访问，不能代表用户等待时间。
