# 观市 Guanshi

### 一个可以追问分析依据的本地 A 股工作台

Local A-share charts, deterministic indicators, and optional DeepSeek Q&A.

输入一只股票，查看日 K、成交量与均线，再问一句：**“最近一次上涨有没有放量？你用了哪几天的数据？”**

观市把行情读取、指标计算和语言解读分开：程序负责数字，助手围绕同一份分析快照继续回答。无需填写密钥，即可通过合成演示数据或自己的 CSV 体验完整的基础流程。

> 当前为早期原型。默认行情由程序合成，默认问答由本地规则生成；配置 DeepSeek 后可启用模型解读。真实行情适配器已经提供，仍需使用自己的权限和网络完成联调。当前版本支持日 K。

[快速开始](#快速开始) · [功能](#功能) · [API 配置](#api-配置) · [数据来源](#数据来源) · [开发与贡献](#开发与贡献) · [本地文件](#本地文件)

## 为什么做这个项目

- **先体验，再接 API**：演示模式与 CSV 分析无需外部密钥，默认启动没有第三方 Python 依赖，也没有前端构建步骤。
- **结论可以回查**：展示数据来源、截止日期、复权方式和计算依据，提供原始行情表及 CSV 导出。
- **问答沿用上下文**：追问成交量或趋势时保留当前快照；明确换股时更新分析对象。
- **区分数据与解读**：关键指标由程序计算。缺少模型 Key 时标记为规则解读，接口失败时明确报错。

## 功能

| 功能 | 当前版本 |
| --- | --- |
| 日 K 与成交量 | 原生 Canvas 绘制，支持悬停查看数值 |
| 均线 | MA5、MA10、MA20 |
| 区间分析 | 5～120 根有效日 K；网页提供常用区间，问答支持调整区间 |
| 量价观察 | 区间收益、成交量倍数、最近一次上涨日及比较日期 |
| 趋势描述 | 根据明确的收益与均线规则描述上涨、下跌或震荡 |
| 连续问答 | 本地规则模式；可选 DeepSeek 工具调用模式 |
| CSV 导入 | 中英文表头、单位换算、复权声明与输入校验 |
| 数据回查 | 来源说明、缺失项、原始数据表、CSV 导出 |
| 行情接入 | 合成演示、CSV；可选 AKShare 与同花顺 Financial-API 适配器 |

初版名称搜索覆盖贵州茅台、平安银行、宁德时代和招商银行及部分别名。其他股票使用六位代码接入真实来源或导入 CSV；完整证券代码表尚待接入。

### 可以这样问

```text
你：分析贵州茅台最近 20 个交易日的走势。
助手：展示 K 线、成交量、区间表现和规则判断。

你：最近一次上涨有没有放量？
助手：指出上涨日期、成交量、此前 5 根日 K 的均量和比较日期。

你：换成平安银行，再看看最近 5 个交易日。
助手：切换分析对象，并同步更新图表和问答依据。
```

用户可以用自然语言说“交易日”，当前计算实际按有效日 K 记录进行。停牌、缺数与市场交易日历的区别，见[分析口径与限制](#分析口径与限制)。

## 快速开始

需要 **Python 3.12 或更高版本**。下载仓库 ZIP 并解压，进入包含 `app.py` 的目录。

### Windows

双击 [`start.bat`](start.bat)，或在项目目录执行：

```powershell
python app.py
```

### macOS / Linux

```bash
python3 app.py
```

浏览器打开 **<http://127.0.0.1:8765>**，选择演示数据，输入 `600519` 即可体验。默认仅监听本机；结束时在启动窗口按 `Ctrl+C`。

演示支持贵州茅台、平安银行、宁德时代和招商银行。演示价格、成交量与日期安排均为测试用途，不能当作真实行情。

## API 配置

仓库根目录提供密钥留空的 [`.env.example`](.env.example)，它是可以提交的公共模板。需要外部服务时，首次将它复制为本机的 `local/.env`。已有 `local/.env` 时直接编辑，保留原来的配置。

Windows：

```powershell
New-Item -ItemType Directory -Path local -Force | Out-Null
Copy-Item .env.example local/.env
```

macOS / Linux：

```bash
mkdir -p local
cp .env.example local/.env
```

填写 `local/.env` 后重启服务。程序默认读取这个路径。

```dotenv
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash

HITHINK_API_KEY=
HITHINK_BASE_URL=https://fuyao.aicubes.cn

MARKET_PROVIDER=demo
PORT=8765
```

| 配置 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY` | 选填；留空使用本地规则问答 |
| `DEEPSEEK_BASE_URL` | 模型服务地址，默认 DeepSeek 官方地址 |
| `DEEPSEEK_MODEL` | 模型名称，按账户当前可用模型修改 |
| `HITHINK_API_KEY` | 选填；同花顺数据服务的独立凭据 |
| `HITHINK_BASE_URL` | 同花顺数据接口地址 |
| `MARKET_PROVIDER` | 默认来源：`demo`、`csv`、`akshare` 或 `hithink` |
| `PORT` | 本机服务端口，默认 `8765` |

- DeepSeek Key 留空时，图表、指标、CSV 和规则问答仍可使用。
- 配置 Key 后，模型请求失败会显示错误，不会冒充成功的模型回答。
- 同花顺 Key 与 DeepSeek Key 分别配置，行情 App 的查看权限与 API 权限也需分别确认。
- 进程环境变量优先于 `local/.env`；更改文件后仍未生效时，也检查当前环境变量。

密钥仅由后台读取，不返回给网页。启用模型后，当前行情证据和近期对话会发送到配置的模型服务；演示与规则模式在本机运行。

接口说明：[DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) · [同花顺 Financial-API](https://github.com/Hithink-Tech-Org/Financial-API#readme)。数据费用与权限以供应商及账号实际政策为准，本项目不承诺第三方接口免费。

## 数据来源

| 来源 | 需要什么 | 说明 |
| --- | --- | --- |
| 演示数据 | 无额外配置 | 固定规则生成的合成日 K，适合先体验界面与问答 |
| CSV | 本地行情文件 | 可离线分析；文件真实性、单位与复权由导入者确认 |
| AKShare | 安装可选依赖 | 已写日 K 适配器；上游可用性与频率限制需要实测 |
| 同花顺 Financial-API | 独立行情 Key | 按账号权限读取历史日 K；适配器尚未使用真实 Key 联调 |

使用 AKShare 时再安装可选依赖：

```bash
python -m pip install -r requirements-optional.txt
```

如需隔离依赖，建议把虚拟环境也放在 `local/` 内。先执行 `python -m venv local/.venv`，然后使用该环境的 Python 安装和运行：Windows 为 `local\.venv\Scripts\python.exe`，macOS / Linux 为 `local/.venv/bin/python`。Windows 启动脚本会优先使用这个本地虚拟环境。

然后在网页中选择对应来源。AKShare 是公开数据接口库，数据范围、用途与限制见[项目说明](https://akshare.akfamily.xyz/introduction.html)。开源代码与上游行情数据的使用权限分别确认。

真实来源查询失败时会报告错误，不会自动拿合成数据替代。页面始终显示当前来源与截止日期。

### 导入 CSV

点击“导入 CSV”，选择 UTF-8 文件，并声明成交量单位、成交额单位与复权方式。至少包含日期、开高低收和成交量，成交额可选；支持对应中文表头。

以下仅为格式示例，数值是虚构的：

```csv
date,open,high,low,close,volume,amount
2026-12-09,10.00,10.30,9.90,10.20,100000,1020000
2026-12-10,10.20,10.50,10.10,10.40,120000,1248000
2026-12-11,10.40,10.60,10.20,10.30,90000,927000
```

- 单位支持成交量“股 / 手”、成交额“元 / 千元 / 万元”，入库后统一为股和元。
- 支持声明不复权、前复权、后复权；不确定时会显示相应提示。
- 文件最大 2 MB、最多 10,000 条日 K；重复日期和矛盾的价格范围会报错。
- 3 行示例不足以计算 20 日指标，数据不足的指标显示为空。
- 导入原始数据暂存在内存，重启后重新查询 CSV 来源需要重导；已创建的分析快照和会话保存在 `local/data/assistant.sqlite3`。

## 分析口径与限制

### 数字从哪里来

```text
近 N 根收益 = (截止日收盘价 / 向前 N 根的收盘价 - 1) × 100%
MA(N)      = 最近 N 根有效日 K 的收盘价均值
成交量倍数 = 当前完整日 K 成交量 / 此前 5 根有效完整日 K 的均量
```

N 根收益需要 N+1 个收盘点。均线及成交量基准不足时返回空值，不补零，不用未来数据补齐指标预热期。

当前趋势规则为：区间收益至少 +2%、收盘价与 MA5 均高于 MA20 时标为上涨；收益至多 -2% 且均低于 MA20 时标为下跌；其余情况标为震荡。历史不足时明确显示。成交量倍数至少 1.5 标为明显放量，至多 0.7 标为明显缩量。这些是描述规则，不是预测收益的保证。

### 当前边界

- 已实现日 K；分钟 K、盘中报价、公告财报、多股对比和自动交易尚未实现。
- 按“有效日 K 记录”计算区间，尚未核验完整交易日历和停复牌状态。N 根 K 线可能跨越更多市场交易日。
- 真实来源与 CSV 保守排除今天的记录，即使今天已收盘也暂不纳入。
- 演示日历仅排除周末，没有排除真实节假日。
- 前复权基准取决于上游，当前版本不适用于要求严格隔离未来信息的历史回测。
- 会话与快照有本地存储，但页面刷新后尚无自动恢复历史对话的界面。
- 核心指标由程序计算；模型的文字推断仍需结合证据审阅。缺少新闻和公告时，不能从 K 线确定涨跌原因。

本项目用于数据观察与研究辅助，不提供收益承诺。

## 实现结构

```mermaid
flowchart LR
    A[演示 / CSV / 行情适配器] --> B[数据校验与单位统一]
    B --> C[程序计算指标]
    C --> D[行情快照]
    D --> E[图表与依据]
    D --> F[规则问答 / DeepSeek 工具调用]
    F --> G[保存会话与当前股票]
    G --> F
```

| 文件 | 职责 |
| --- | --- |
| [`app.py`](app.py) | 启动本机服务 |
| [`stock_agent/market.py`](stock_agent/market.py) | 数据来源适配、校验、单位与口径 |
| [`stock_agent/indicators.py`](stock_agent/indicators.py) | 均线、收益、量价与趋势规则 |
| [`stock_agent/chat.py`](stock_agent/chat.py) | 规则回答、DeepSeek 请求与工具调用 |
| [`stock_agent/store.py`](stock_agent/store.py) | SQLite 快照与会话 |
| [`stock_agent/server.py`](stock_agent/server.py) | HTTP 接口与静态网页 |
| [`web/`](web/) | 无外部 CDN 的原生网页与 Canvas 图表 |
| [`tests/`](tests/) | 指标、适配器、问答及 HTTP 离线测试 |

主要接口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/config` | 来源与模型的配置状态，不包含密钥 |
| `GET /api/analyze?symbol=600519&lookback=20&provider=demo` | 创建分析快照 |
| `POST /api/chat` | 提问；传入 `message`、`snapshot_id`，追问携带 `session_id` |
| `POST /api/import` | 导入 CSV，可声明 `volume_unit`、`amount_unit`、`adjustment` |
| `GET /api/export?snapshot_id=...` | 导出当前快照的日 K |

## 开发与贡献

运行离线测试：

```bash
python -B -m unittest discover -s tests -v
```

前端语法检查可选，需要 Node.js：

```bash
node --check web/app.js
```

测试使用临时数据库、模拟响应和本机端口，不需要真实密钥，也不调用外部模型或行情。`-B` 避免运行测试时在源码目录生成字节码缓存。测试通过不代表真实数据源已经连通。

欢迎通过 Issue 提出问题或提交 PR。反馈时提供复现步骤、数据来源、Python 版本、错误提示和不含私密信息的最小样例。新增行情适配器时说明日期、复权、单位与缺失项处理，并附离线测试。

接下来的方向：

- [ ] 完整股票代码表与名称搜索
- [ ] 市场交易日历、停复牌状态及数据缺口识别
- [ ] 真实行情与模型的联调记录
- [ ] CSV 原始数据持久化
- [ ] 分钟 K 与盘中数据能力验证
- [ ] 公告、财报与大盘对比

## 本地文件

实际配置、运行数据和缓存集中在项目的 `local/` 文件夹。根目录的 **[`.env.example`](.env.example)** 只保留空白密钥模板，可以提交到仓库。

```text
stock-agent/
├── .env.example              公共配置模板，密钥留空
├── app.py                   启动入口
├── stock_agent/              后台源码
├── web/                      网页源码
├── tests/                    离线测试
└── local/                    由你在 Git 工具中自行排除
    ├── .env                  本机实际配置与密钥
    ├── data/assistant.sqlite3 分析快照和会话数据库
    ├── cache/                运行时 Python 字节码缓存
    └── .venv/                可选的本地虚拟环境
```

启动程序会把运行缓存写入 `local/cache/`。如果另外保存含密钥的 API JSON、日志、私人行情文件或导出结果，也统一放到 `local/` 里；**程序实际加载的是 `local/.env`，不会自动读取其他 API JSON 文件**。

请在自己的 Git 工具中自行排除整个 `local/`，并在提交前确认它未被暂存或跟踪。创建这个文件夹本身不会让 Git 自动忽略它。公开提交源码和空白配置模板即可。

## 致谢与许可

设计参考了以下项目的工具组织、数据溯源、上下文和工作台思路：

- [fin-agent](https://github.com/YUHAI0/fin-agent)
- [CNEquity](https://github.com/rootSunc/CNEquity)
- [multi-agent-trading](https://github.com/wyh22/multi-agent-trading)
- [nga-wolf-watcher](https://github.com/huangbwww/nga-wolf-watcher)

当前实现按本项目需求编写，未直接复制这些仓库源码。若后续引入其代码，按实际许可证保留对应声明。

当前目录尚未包含 `LICENSE`，正式开源发布前需确定并补齐项目许可；第三方服务、依赖和行情数据分别遵循其自身条款。参见 [GitHub 许可说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)。

如果观市对你有用，欢迎点一颗 Star，也欢迎用具体的 Issue 和 PR 一起改进。
