# 熬鹰投资研究代理

面向主流币与美股科技股的事件研究。Codex CLI 使用项目子代理 `aoying_investor`，OpenCode 使用命名代理 `aoying-investor`。两个入口读取同一份本机画像、证据库和策略手册。

## 安装

需要 macOS、Linux 或 WSL、Python 3.9+，以及已配置模型的 [Codex CLI](https://learn.chatgpt.com/docs/cli) 或 [OpenCode](https://opencode.ai/docs/)。数据命令使用 Python 标准库。

```sh
git clone git@github.com:YTU94/aoying-investor.git
cd aoying-investor
./investor.sh init
./investor.sh doctor
```

`init` 创建本机画像、凭据模板和 SQLite 表，重复运行保留已有内容。默认使用 `~/.local/share/aoying-investor`。以往本机安装可继续使用同一目录。要另开独立实例，在终端设置 `AOYING_INVESTOR_HOME` 后再运行 `init`。

## 用模型

**Codex CLI** 沿用 `codex login` 的授权和当前模型设置。交互入口会显式注册项目子代理。

```sh
./investor.sh codex '调用 aoying_investor，按我的画像给一份 ETH 观察计划，列出证据、入场和失效条件。'
./investor.sh codex exec --ephemeral '调用 aoying_investor，读取本机画像并简述观察池。'
```

**OpenCode** 使用本机 OpenCode 已配置的模型提供方。可追加 `--model` 指定 OpenCode 模型列表里的模型标识。命名代理也可在 OpenCode 中作为子代理调用。 [OpenCode 提供方](https://opencode.ai/docs/providers/) · [OpenCode 代理](https://opencode.ai/docs/agents/)

```sh
./investor.sh opencode '按我的画像核对 ETH 与 NVDA。给出来源、条件和失效时间。'
```

CLI 的模型登录与数据服务凭据独立配置。模型根据任务读取授权范围内的画像和证据。会话联网受限时，可先在终端运行 `sync` 和 `market`，再把结果交给模型研究。

## 本地数据

| 命令 | 用途 |
|---|---|
| `./investor.sh doctor` | 查看目录、CLI、数据库及配置状态 |
| `./investor.sh profile` | 读取本机投资画像 |
| `./investor.sh sync` | 采集方程式快讯和已接通的 X 时间线 |
| `./investor.sh status` | 查看档案覆盖、采集状态与画像路径 |
| `./investor.sh search '经济数据' --kind interview` | 按关键字与类型查证据 |
| `./investor.sh show 记录ID` | 查看原文、出处与时间 |
| `./investor.sh market` | 查看同市场行情与已收 15 分钟 K 线 |
| `./investor.sh alerts` | 回查本机已登记建议 |

数据目录里的 `.env` 可填写 X 的 `X_BEARER_TOKEN`，以及 Alpaca 的 `APCA_API_KEY_ID`、`APCA_API_SECRET_KEY` 和 `ALPACA_ACCOUNT`。终端同名变量优先。Alpaca 时钟默认使用 `paper`，实盘账户可设为 `live`。币安合约行情和方程式公开快讯可直接查询。 [X 时间线](https://docs.x.com/x-api/users/get-posts) · [Alpaca 行情](https://docs.alpaca.markets/us/docs/about-market-data-api) · [币安行情](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)

新实例从空档案开始。同步时先补近期 X，再按游标增量。可用 `./investor.sh import 文件.jsonl` 导入自己可使用的历史档案，每行一条记录。示例结构如下。

```json
{"id":"example:1","kind":"interview","source":"示例","url":"https://example.org/interview","published_at":"2025-01-01T12:00:00Z","time_basis":"原文时间","title":"示例标题","body":"本机保存的原文"}
```

SQLite 保存正文版本、原文发布时间、首次收取时间、X 游标和建议。编辑数据目录里的 `profile.json` 可修改观察池和研究周期。单笔风险与名义仓位上限分别以 USD、USDT 填写，允许方向填 `long` 或 `short`。风险额度或方向未确认时给观察计划。

## 策略和建议

[策略手册](PLAYBOOK.md)记录公开渠道和 ETH 回放规则。模型写明事件如何影响买卖盘，按同一市场行情核对信号，再给入场区间、分批、止损、止盈和失效。个人画像、凭据、SQLite 档案及建议都存储在本机数据目录。

要复核一条建议，将下面的字段存成 JSON，再运行 `./investor.sh claim 计划.json`。价格用于演示字段结构，实际检查以匹配的本机事件和最新有效行情为准。

```json
{
  "evidence_id": "eqn:替换为本机新闻ID",
  "market": "crypto_futures",
  "symbol": "ETHUSDT",
  "side": "short",
  "trigger": 2400,
  "entry": [2390, 2400],
  "stop": 2450,
  "targets": [2350, 2250],
  "expires_at": "2027-01-01T10:00:00+08:00",
  "thesis": "说明事件传导",
  "invalidation": "说明哪种行情证伪"
}
```

可用 `codex exec` 或 `opencode run` 接入本机定时检查。建议需通过事件时间、收盘触发、报价、方向、仓位上限和去重检查。真实交易由用户执行。

```sh
python3 -B -m unittest -v
```
