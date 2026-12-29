# 环境准备与复现说明

## 已有机器

本机在 Windows、Conda Python 3.11.18、CPU 版 PyTorch 2.7.1、Node 26.13 和 Docker Desktop 上验收。项目路径若有空格或中文，用双引号。以下命令适用于 Anaconda Prompt（CMD），每个新窗口都要重新设置变量。

~~~bat
cd /d "D:\agent开发项目\bianying-learning"
conda activate bianying
set "PY=%CONDA_PREFIX%\python.exe"
"%PY%" -V
docker ps -a --filter name=bianying
docker volume inspect bianying_milvus_data bianying_neo4j_data
~~~

如果激活后路径仍有问题，本机可直接执行 `set "PY=D:\Anaconda\envs\bianying\python.exe"`。已有环境、数据卷和密码不要重复初始化，直接回到 [README 启动步骤](../README.md)。旧的 `bianying-redis`、`bianying-milvus`、`bianying-neo4j` 保持停止。禁止让两套数据库进程同时写同一卷。

## 新机器或新环境

本节未在全新电脑验收。仓库未分发第三方源码、模型权重和文献原件。请先确定资源使用权，所列许可证仅为本地文件标识，不代表有权再分发权重。

~~~bat
conda create -n bianying python=3.11 pip
conda activate bianying
set "PY=%CONDA_PREFIX%\python.exe"
"%PY%" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.7.1+cpu torchvision==0.22.1+cpu
"%PY%" -m pip install -r requirements-win.txt
"%PY%" -m pip check
npm.cmd --prefix frontend --cache ".downloads\npm-cache" ci
npm.cmd --prefix frontend --cache ".downloads\npm-cache" run build
if not exist .env copy .env.example .env
~~~

[运行环境快照](environment-win.txt)用于对比版本。[直接依赖](../requirements-win.txt)来自本机安装记录，不保证新平台能按相同版本安装。`.env` 中填写所用服务的 `DASHSCOPE_API_KEY` 或 `DEEPSEEK_API_KEY`。两者都配好后才能实测切换。改配置后重启后端。

### 本地模型清单

将资源放入 `models/`。源码目录名影响 Python 导入。离线回归只需安装 Python 依赖。第三方模型源码在调用相应检测器时导入，真实检测还要准备权重。请对照 [来源清单](sources.json) 的版本及 [文件指纹](resources.sha256) 检查文件。示例命令 `certutil -hashfile models\D3\resnet18-f37072fd.pth SHA256`。

| 子目录 | 需要保留的内容 | 来源和差异 |
|---|---|---|
| `cnn-detection-reference` | `demo.py`、`networks/`、`weights/blur_jpg_prob0.5.pth` | [CNNDetection](https://github.com/PeterWang512/CNNDetection/tree/ea0b5622365e3a9cd31d1b54b6b5971131a839ab)。本地 demo 的推理块已统一缩进，支持 `--use_cpu`。本机 LICENSE.txt 标明 CC BY-NC-SA 4.0。 |
| `UniversalFakeDetect` | `models/clip/`（含 BPE 词表）、`ViT-L-14.pt`、`pretrained_weights/fc_weights.pth` | [UniversalFakeDetect](https://github.com/WisconsinAIVision/UniversalFakeDetect/tree/030495aea3300a8b54c0ec37ec7fe1dd7e63c619)。本地从文件加载 CLIP 编码器和分类头。源码 LICENSE 标明 MIT。 |
| `D3` | `resnet18-f37072fd.pth`、README | [D3](https://github.com/Zig-HS/D3/tree/c798fbc57fe0c4198d63a73732c2c0f9e4b4816c) 与 [ResNet-18 权重](https://download.pytorch.org/models/resnet18-f37072fd.pth)。本地适配在 app/detectors/d3.py，配置不同于论文主表。源码 LICENSE 标明 MIT。 |
| `AIGVDet` | `core/`、`networks/`、`checkpoints/original.pth`、`checkpoints/optical.pth`、`raft_model/raft-things.pth` | [AIGVDet](https://github.com/multimediaFor/AIGVDet#readme)。检查 RAFT 包内相对导入，例如 raft.py 的 `from .update import ...` 和 corr.py 的 `from .utils.utils import ...`。本地快照未确认提交号和项目级授权。 |
| `multilingual-e5-small` | `tokenizer.json`、`onnx/model_quantized.onnx` | [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small)。使用 CPU、384 维。按本地指纹确认量化件，未核实具体导出版本。 |

### 新建空卷与知识库

仅当**全新安装且无数据卷**时运行以下命令。若迁移已有 Neo4j 卷，需要配套的旧 `data/knowledge/neo4j.env`。生成新文件不会更改旧账号密码。`x` 模式会拒绝覆盖文件。

~~~bat
docker volume create bianying_milvus_data
docker volume create bianying_neo4j_data
"%PY%" -c "from pathlib import Path; import secrets; p=Path('data/knowledge/neo4j.env'); p.parent.mkdir(parents=True,exist_ok=True); f=p.open('x',encoding='utf-8'); f.write('NEO4J_AUTH=neo4j/'+secrets.token_hex(20)+'\n'); f.close()"
if not exist data\knowledge\raw mkdir data\knowledge\raw
if not exist data\knowledge\sources.json copy docs\sources.json data\knowledge\
if not exist data\knowledge\experiments.csv copy docs\experiments.csv data\knowledge\
docker compose config --quiet
docker compose up -d
docker compose ps
~~~

按 [sources.json](sources.json) 中的路径准备四份 README 和 `raw/cnn.pdf`、`ufd.pdf`、`d3.pdf`、`aigv.pdf`。实验坐标表 [experiments.csv](experiments.csv) 绑定 PDF 版本。遇到版本不符应手动核对页、表、行、列，不可只改散列值。

~~~bat
"%PY%" -m app.knowledge.ingest
"%PY%" -m app.knowledge.check
"%PY%" -m app.knowledge.cli build
"%PY%" -m app.knowledge.graph_cli build
"%PY%" -m scripts.check_evidence
"%PY%" -m app.agents.knowledge_client benchmark
~~~

等服务可连接才执行建库。已有索引只做最后两条只读核验。额外样本 `samples/fake.png` 和 `samples/flower.mp4` 用于复跑之前的性能测试，网页可以直接上传自己的非敏感图片和短视频。

## 两种启动模式

双击项目根目录的 `启动辨影.bat` 即可进入完整模式。它使用本机 Docker Desktop 的 Linux 引擎，检查到引擎未就绪时会尝试 `docker desktop start`，然后让 Compose 按依赖顺序启动。已有容器不会自动重建。首次安装缺少外部数据卷、数据库凭据或模型时，仍需先完成上面的准备。

只需应用服务时双击 `启动辨影-轻量.bat`。也可以在激活环境后从项目根目录运行 `python scripts/start_dev.py --mode full` 或 `python scripts/start_dev.py --mode lite`。两种模式均支持 `--no-browser`。

聊天中的图片检测、视频任务和报告工具依赖 Redis 7 容器。确认后端 `.env` 中 `REDIS_ENABLED=true`、`REDIS_PORT=16379`。轻量入口不管理 Docker，需要单独启动 Redis 时在项目根目录执行 `docker compose up -d --wait redis`。完成后仅在它由你手动启动时执行 `docker compose stop redis`。普通文字聊天和手动检测可以离线使用本地存储，云端回答仍需 API 密钥和网络。

## 容器和故障排查

| 服务 | 本机入口 | 检查 |
|---|---|---|
| Redis | 127.0.0.1:16379 | `docker compose exec -T redis redis-cli ping` 返回 PONG。临时缓存停止后消失。 |
| etcd | 仅 Compose 网络，2379 不映射宿主机 | `docker compose exec -T etcd /usr/local/bin/etcdctl endpoint health`。管理 Milvus 元数据。 |
| Milvus | 127.0.0.1:19538 | `"%PY%" -m app.knowledge.cli search "D3 second-order features" --source d3_paper`，检查片段编号。 |
| Neo4j | Browser 17474，Bolt 17687 | `"%PY%" -m app.knowledge.graph_cli compare`，核对 GenVideo 的表 1。 |

原内嵌 etcd 在这台机器启动时出现 `panic: etcdserver: leader changed`。单独启动 etcd 后，Compose 等待其健康检查通过才启动 Milvus。两者共用原卷，etcd 只使用 `/var/lib/milvus/etcd`，Milvus 禁用内嵌 etcd。相关参数见 [Milvus 单机示例](https://github.com/milvus-io/milvus/blob/master/scripts/standalone_embed.sh) 和 [etcd 配置参考](https://etcd.io/docs/v3.5/op-guide/configuration/)。

- 第 24 天修改前在本机额外保留一份停止状态的卷副本 `bianying_day24_milvus_backup`，内容比对通过。它不参与日常启动，也不会自动同步。不要用旧容器启动活跃卷。
- `docker compose ps -a` 查看退出状态，`docker compose logs --tail 40 milvus etcd` 查看启动原因。只看本机终端，不要把完整日志或展开的配置贴到公开仓库。
- 完整模式会检查 etcd 健康状态、Redis PING、Neo4j 查询和 Milvus 集合列表。仅检查现有连接可执行 `python -m scripts.check_databases` 检查后三项。若运行中更改了配置，先关闭原应用，再重新启动。
- 等 Worker 处理完任务，启动窗口按回车。启动前就运行的容器会继续运行。如果需要释放这部分内存，确认没有其他程序依赖后再从项目根目录运行 `docker compose stop`。轻量模式本身不会停止任何容器。
- 若频繁 401，重启后重新登录。登录密钥由当前 API 进程生成。访问普通聊天、研究问答需要正确的云端配置。
