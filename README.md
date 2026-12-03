# 城市天气与空气质量出行助手

将同一城市的逐小时天气与空气质量预报合并显示。可以安排连续户外活动，也可以比较去程与返程的天气、空气质量和穿搭。支持表单和自然语言查询，可回放历史快照并下载 CSV、JSON。

## 启动

需要 Python 3.11 或更新版本。在 Windows PowerShell 中进入源码目录后运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

也可以运行 `run.ps1`。浏览器打开 `http://127.0.0.1:5000`，填写城市、日期、时段和活动后查询。输入“明天下午在上海跑步”可试用规则解析。AI 配置完成后，可输入“明天下午想去上海跑个步”试用自动解析。

## 配置 AI

在启动服务的同一 PowerShell 窗口中设置三个环境变量。以 DeepSeek 为例：

```powershell
$env:MODEL_BASE_URL = 'https://api.deepseek.com'
$env:MODEL_NAME = 'deepseek-flash'
$taskKey = Read-Host 'DeepSeek API Key' -AsSecureString
$env:MODEL_API_KEY = [System.Net.NetworkCredential]::new('', $taskKey).Password
.\.venv\Scripts\python.exe app.py
```

自动解析先尝试规则，未匹配时交给模型。配置同时启用 AI 穿搭、偏好选时段和 AI 解析。手动表单、规则解析、天气依据、程序推荐和历史回放可直接使用。

## 查询与数据

- 项目按城市当地日期提供包含当天在内的 5 天查询。天气字段包括气温、体感温度、降水概率和 10 米风速，空气质量字段包括 PM2.5 和 European AQI。
- 选定城市后，系统以同一坐标和时区并行请求 Open-Meteo 的天气和空气质量接口，再按当地小时对齐。界面将缺失值显示为“暂无”。
- 相对优选小时先按项目提示等级排序，再比较降水、风速、PM2.5 和 European AQI 的相对阈值评分。
- 预测缓存有效期为 15 分钟。勾选“重新获取最新预测”可直接请求接口。若接口暂不可用而有同一发起日的缓存，页面显示已有预测并标明获取时间。
- `data/travel.sqlite3` 保存采集时间、原始响应、融合值和生成成功的建议。CSV 包含行程标签、体感温度及单位。JSON 同时保存程序判断、AI 输出和依据。历史记录中的规则穿搭会标明来源。

数据来源：[Open-Meteo 天气](https://open-meteo.com/en/docs)、[Open-Meteo 空气质量](https://open-meteo.com/en/docs/air-quality-api)和[CAMS](https://atmosphere.copernicus.eu/)。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe evaluate_parser.py --date 2026-11-15
```

解析脚本按 35 条可解析和 13 条需澄清输入报告结果。参数 `--rule-only` 用于单独运行规则基线。用 `--output data/parser-run.json` 保留过去的 JSON 和 CSV。模型评测使用 API 额度。

运行 `python verify_live.py` 可保存上海次日往返骑行和连续跑步快照，并校对回放和导出。配置模型后，验证记录包含同快照的规则和 AI 穿搭。加 `--benchmark` 可运行三组串并行采集对照。浏览器页面另记录确认地点到预报可见、预报可见到建议完成的耗时。

运行 `python compare_collection.py` 可获取单城降雨、双城跑步和缺城市澄清三题的轨迹。该实验需要模型和 Open-Meteo 网络，报告分别记录参考字段、固定全量数据、Agent 请求量、传给模型的数据量和耗时。

## 连续出行时段

在表单选择 1 至 4 小时的活动时长。查询会在所选日期和时段内比较仍可出发的整点，要求每个小时预测完整、时间连续。包含“暂不推荐”小时的组合会被排除。候选时段先比较最差小时的提示等级，再比较各小时的四项指标评分总和，同分时优先较早出发。结束时间表示活动结束的当地整点。新查询的推荐随历史快照和 JSON 导出保存。

可选填“怕风”或“尽量晚出发”。这两类明确偏好由程序直接选择并展示依据。需要权衡多个条件的复合偏好会交给 AI，后端会校验其选择是否属于合格候选。只有一个合格窗口时直接显示该窗口。

## 往返穿搭

输入“明天早上八点在上海骑车上课，晚上六点回家，穿什么？”，或手动选择“出门与返程穿搭”，核对整点后查询。只填出门整点可查单程。“晚上回来”会请用户补选返程整点。

页面先显示去返程指标、体感温差及出行提示，再基于同一份快照生成出门、随身携带和返程调整建议。超时可在原位重试。回放读取当时保存的建议。

实施状态与验证结果见[项目技术设计与汇报进度](项目技术设计与汇报进度.md)。
