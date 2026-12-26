# 城市天气与空气质量出行助手

将同一城市的逐小时天气与空气质量预报合并显示。可以安排连续户外活动，也可以比较去程与返程的天气、空气质量和穿搭。支持表单和自然语言查询，可回放历史快照并下载 CSV、JSON。

## 本机快速启动与验收

在项目目录打开 PowerShell。以下命令独立使用，均由项目内的启动文件定位同级 lab5 目录。

| 命令 | 用途 |
| --- | --- |
| ./start_ai.cmd | 启动完整网站，在当前 Python 进程内从 Lab5 读取密钥，只用于 DeepSeek 官方接口。会按实际模型调用计费。 |
| ./run.ps1 | 启动普通网站。存在 Lab5 环境和模型缓存时启用本地语义检索，不自动加载密钥。加 -Standalone 可强制使用项目自身的虚拟环境。 |
| ./verify.cmd | 检查系统代理路径、上海预报、报道、和风配置，验证 RAG、抽取与 Agent。使用 Lab5 的 DeepSeek 配置，结果写入 data/check-时间/checks.json。 |
| ./review.cmd | 重试本时段失败的报道采集，再用临时 Chrome 配置渲染四个页面视图，截图保存在 data/page-check。无付费调用。 |

启动后访问 http://127.0.0.1:5000 。使用示例问答前需先点击示例，再点「提问」。打开当前批次可以查看采集时间。离线样本和生产库分开展示。

### 联网问题

先看 check_live.py 输出中的“网络路径”。使用代理时，测量的是到代理的 TCP 连接，不是网站响应时间。若多个站点同时显示代理连接超时，在运行网站的同一个 PowerShell 确认系统代理客户端是否运行、系统代理端口是否与客户端一致。若仅受限执行环境超时、本机验证通过，请保留原网络设置。域名解析失败、HTTP 错误与返回字段缺测分别处理。天气接口超时不会自动修改系统代理。

上海要闻只对 robots.txt 返回 404 或 410 的情况按未提供规则处理，仍执行访问间隔和每轮三篇的限制。拒绝访问、限流、服务器故障和网络超时仍停止。文章链接返回 404 会记录具体地址。重试网页任务可运行 python pipeline.py --web-only --retry-failed 。

## 启动

需要 Python 3.11 或更新版本。在 Windows PowerShell 中进入源码目录后运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

也可以运行 `run.ps1`。浏览器打开 `http://127.0.0.1:5000`，填写城市、日期、时段和活动后查询。输入“明天下午在上海跑步”可试用规则解析。AI 配置完成后，可输入“明天下午想去上海跑个步”试用自动解析。

## 采集与分析

打开 [采集与分析](http://127.0.0.1:5000/lab) 可查看结构化数据。另开一个终端进入项目目录，使用与网站相同的 APP_DATABASE 设置。以下命令二选一。

~~~powershell
.\.venv\Scripts\python.exe pipeline.py --cities 上海 杭州
.\.venv\Scripts\python.exe pipeline.py --watch
~~~

第一条立即执行一轮。第二条立即运行并每小时继续，按 Ctrl+C 停止，关闭终端后不会自动启动。默认上海、杭州、北京、广州、成都；按 UTC 小时为每座城市分配一个批次。[上海要闻](https://www.shanghai.gov.cn/nw4411/index.html) 每 UTC 日最多一轮，每轮最多三篇，站点禁止或 robots 网络不可达时停止抓取。可加 --skip-web 跳过网页，或加 --extract 允许把新报道正文片段发送给已配置模型补充提取。每个时段的失败也会记入日志，同一时段重复运行会跳过。修复网络后加 --retry-failed 可重试当前时段已失败或中断的任务，成功记录会跳过，原失败日志保留。

联网受限时，可以将已保存的上海要闻文章 HTML 导入本机库。以下示例中的文件需与 URL 对应。程序只读取本地文件，检查地址格式、页面声明的 canonical（如有）和正文，按正文去重，标注「本地 HTML」。它无法独立验证文件真实性。

~~~powershell
.\.venv\Scripts\python.exe pipeline.py --import-html https://www.shanghai.gov.cn/nw4411/20250126/b65ff1b3a7a047cebdbf041008b33ac2.html .\article.html
~~~未命中气象文章和网络失败分别记录。

趋势图展示最近有数据的批次，按目标日期汇总；「相邻批次的预报修订」只比较两次预测共有的目标小时。历史记录中的空值不参与均值。未配置模型时也可以使用规则穿搭、本地知识检索和离线演示。

## 知识问答与自动采集

在查询结果点「结合这份预报提问」，例如「早晚温差大，骑车怎么穿？」。问答引用项目规则、公开穿衣和骑行资料。问「上海历史寒潮报道」会额外检索本机采集库的相关段落，离线样本不会混入。配置模型后，知识问答会将问题、召回片段及所选快照摘要发送给模型。引用编号或数字校验不通过时，直接显示原文。

Agent 模式独立发起联网查询，例如「上海和杭州明天下午哪里更适合跑步？」。下方列出实际工具调用。多候选城市无法唯一匹配时请使用首页选点。详见[实现与实验记录](docs/采集与融合实验.md)。

### 可移植的语义检索环境

基础环境只需 requirements.txt。独立部署需要混合检索时，在独立虚拟环境安装 requirements-semantic.txt，将 BGE_CACHE 设为 FastEmbed 缓存目录，确保已有 Qdrant 版 BAAI/bge-small-zh-v1.5 的 ONNX 文件，再设置 WEATHER_SEMANTIC=1。模型以本地模式加载，Chroma 索引保存在 data/weather-chroma，语料变更时以内容指纹区分集合。索引不可用时仍可使用 TF-IDF。知识卡片采用混合检索，预报数值从快照读取，归档问题在已采集报道中查找。运行 python evaluate_retrieval.py --semantic 对照三种方法。

## 配置 AI

在启动服务的同一 PowerShell 窗口中设置三个环境变量。以 DeepSeek 为例：

```powershell
$env:MODEL_BASE_URL = 'https://api.deepseek.com'
$env:MODEL_NAME = 'deepseek-flash'
$taskKey = Read-Host 'DeepSeek API Key' -AsSecureString
$env:MODEL_API_KEY = [System.Net.NetworkCredential]::new('', $taskKey).Password
.\.venv\Scripts\python.exe app.py
```

自动解析先尝试规则，未匹配时交给模型。配置同时启用 AI 穿搭、复合偏好选时段和 AI 解析。手动表单、规则解析、天气依据、程序推荐和历史回放可直接使用。

## 查询与数据

- 项目按城市当地日期提供包含当天在内的 5 天查询。确认城市后，页面显示当地的“明天”并更新日期范围。“今天／明天／后天”按所选城市换算，明确填写或手动修改的日期保留原值。天气字段包括气温、体感温度、降水概率和 10 米风速，空气质量字段包括 PM2.5 和 European AQI。
- 选定城市后，系统以同一坐标和时区并行请求 Open-Meteo 的天气和空气质量接口，再按当地小时对齐。界面将缺失值显示为“暂无”。
- 相对优选小时先按项目提示等级排序，再按活动权重比较降水、风速、空气与体感温度偏离度。
- 预测缓存有效期为 15 分钟。勾选“重新获取最新预测”可直接请求接口。若接口暂不可用而有同一发起日的缓存，页面显示可覆盖本次查询的已有预测并标明获取时间。若新预报缺少去程或返程所需指标，或无法覆盖所选活动时长的一段连续整点，而旧缓存能覆盖该行程，页面会显示旧预报的采集时间和回退原因。没有完整缓存时可查看新预报已返回的数值。指标完整但天气转差时，页面采用新预报。
- `data/travel.sqlite3` 保存采集时间、原始响应、融合值和生成成功的建议。CSV 包含行程标签、体感温度及单位。JSON 同时保存程序判断、AI 输出和依据。历史记录中的规则穿搭会标明来源。

数据来源：[Open-Meteo 天气](https://open-meteo.com/en/docs)、[Open-Meteo 空气质量](https://open-meteo.com/en/docs/air-quality-api)和[CAMS](https://atmosphere.copernicus.eu/)。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe evaluate_parser.py --date 2026-11-15
```

安装 Node.js 后可运行 `node --test tests/test_local_dates.cjs`，用固定时钟验证纽约和上海的日期提交。

解析脚本按 35 条可解析和 13 条需澄清输入报告结果。参数 `--rule-only` 用于单独运行规则基线。用 `--output data/parser-run.json` 保留过去的 JSON 和 CSV。模型评测使用 API 额度。

运行 `python verify_live.py` 可保存上海次日往返骑行和连续跑步快照，并校对回放和导出。配置模型后，验证记录包含同快照的规则和 AI 穿搭。加 `--benchmark` 可运行三组串并行采集对照。浏览器页面另记录确认地点到预报可见、预报可见到建议完成的耗时。

运行 `python compare_collection.py` 可获取单城降雨、双城跑步和缺城市澄清三题的轨迹。该实验需要模型和 Open-Meteo 网络，报告分别记录参考字段、固定全量数据、Agent 请求量、传给模型的数据量和耗时。字段覆盖率按城市、小时、字段与参考采集求交；引用正确率逐项与原始响应核值。给出双城跑步优选结论前，须在请求的每个当地整点引用两地同单位的气温、降水概率、风速、PM2.5 和 European AQI。任何一项缺失或单位不匹配，都只展示现有依据和缺项，不给出优选城市。报告另以固定采集的完整跑步指标复核优选城市，分别记录一致、不一致、同分、未给出优选或参考数据不足。

### 离线回放上海示例

在首页打开「离线演示」可查看[上海样本](docs/examples/shanghai-demo.json)和[11 月样本](docs/examples/shanghai-november.json)。切换批次可查看每批 120 个目标小时，三批数据均不写进采集库。选择 11 月 11 日开始的批次，比较气温和 PM2.5 的缺测情况，展开「查看逐时段对照」可核对空气质量对跑步时间的影响，页面还可以导出本批 CSV。若还要演示历史回放，在项目目录运行以下命令替代 app.py，服务关闭后临时数据库自动清理。

~~~powershell
.\.venv\Scripts\python.exe demo.py
~~~

在「历史查询」中选择 2026-12-06 的上海 08:00／18:00 骑行或下午两小时跑步记录，即可回放和导出。原快照未保存模型建议，可点击「结合这份预报提问」按现行规则重新解读。

同次采集的规则穿搭和三轮串并行耗时见[联网验收记录](docs/examples/verification.json)。本次运行未配置模型。48 条意图解析规则复测可查看[逐条 JSON](docs/examples/parser-evaluation-20261202-rule.json) 和 [CSV](docs/examples/parser-evaluation-20261202-rule.csv)。

## 官方天气预警（可选）

查询预测时，页面在独立卡片里显示和风天气转发的官方预警。查询对象是**已确认地点的坐标**，不是整座城市、往返路线或未来时段。预警只展示，不改变分数、推荐时段或穿搭。接口未配置或失败时，原有预报照常显示，预警状态标为未核实；只有查成功没有有效公告时才显示未返回预警。

在启动应用的 PowerShell 窗口内设置变量。把下面的主机名换成[和风天气控制台的 API Host](https://dev.qweather.com/docs/configuration/api-host/)，不要带 `https://`、端口或路径。密钥仅留在本机：

```powershell
$env:QWEATHER_API_HOST = '你的独立主机名.qweatherapi.com'
$weatherKey = Read-Host '和风天气 API Key' -AsSecureString
$env:QWEATHER_API_KEY = [System.Net.NetworkCredential]::new('', $weatherKey).Password
.\run.ps1
```

预警使用[新版实时预警接口](https://dev.qweather.com/docs/api/warning/weather-alert/)。历史查询和 JSON 保留当次查询时保存的结果及来源说明，离线回放不重新查预警；旧记录显示未保存预警。预报命中同一缓存时，历史列表按预警状态及公告内容保留不同版本；仅预警检查时间变化时合并显示最近一次。CSV 仍只包含预测表。当前使用构造响应验证，真实接口待本机配置后验收。

## 连续出行时段

在表单选择 1 至 4 小时的活动时长。查询会在所选日期和时段内比较仍可出发的整点，要求每个小时预测完整、时间连续。包含“暂不推荐”小时的组合会被排除。候选时段先比较最差小时的提示等级，再比较各小时的四项指标评分总和，同分时优先较早出发。结束时间表示活动结束的当地整点。新查询的推荐随历史快照和 JSON 导出保存。

可选填“怕风”或“尽量晚出发”。这两类明确偏好由程序直接选择并展示依据。需要权衡多个条件的复合偏好会交给 AI，后端会校验其选择是否属于合格候选。只有一个合格窗口时直接显示该窗口。

## 往返穿搭

输入“明天早上八点在上海骑车上课，晚上六点回家，穿什么？”，或手动选择“出门与返程穿搭”，核对整点后查询。只填出门整点可查单程。“晚上回来”会请用户补选返程整点。

页面先显示规则穿搭、去返程指标、体感温差及出行提示，再基于同一份快照生成出门、随身携带和返程调整建议。超时可在原位重试。回放读取当时保存的建议。

实施状态与验证结果见[项目技术设计与汇报进度](项目技术设计与汇报进度.md)。
