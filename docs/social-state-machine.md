# 会话驱动重构设计（对齐 qq-bridge）

> 状态：**设计稿，待评审**。对应目标版本 `0.15.0`。
> 参考：qq-bridge `v0.2.2`（已停止维护，仅作设计参考，不跟上游）。
> 约束：`miaoli_bot` 主包不动；通道对外接口仍是 `BaseChannel.drain()` / `reply()`。

## 0. 一句话

把「渠道每攒一窗就喊主包跑一次图」改成「渠道维护每个会话的**社交状态**，只在状态机判定该说话时才提交一窗」；
「跟随窗口」不再是一组按消息计数的触发器，而是 `active` 状态的一部分。

## 1. 现状与问题

### 1.1 现有模块

| 模块 | 现在管什么 |
| --- | --- |
| `core/buffers/thread_backlog.py` | 积压队列 + 跟随额度 + 随机冷却，三件事混在一起 |
| `main.py` | 事件入口 + 观察任务句柄 + 静默提交 + 随机判定 |
| `core/channel/qq_channel.py` | `drain()` 取就绪区、`reply()` 发送并开跟随窗口 |
| 就绪区 + `please_run_graph()` | 隐式的排队层，没有上限也没有状态 |

### 1.2 已知问题

1. **跟随窗口会自激**：回复成功就 `open_followup()` 重置额度，跟随里的回复又续窗，只要群里没安静满 5 分钟就永远关不掉（0.14.1 已堵，但语义仍不对）。
2. **一条消息一次跑图**：跟随期间每条普通消息都算触发、观察任务提交一次就结束，间隔超过 `quiet` 的消息各成一窗。
3. **没有状态**：diving / active / 退场这些概念不存在，跟随窗口只是两个数字。
4. **没有限流**：只有随机冷却 120s，跟随窗口本身没有次数上限，一次被叫最多能连带跑 8 次图。
5. **不可回放、不好测**：逻辑散在 async 任务里，只能靠线上日志观察。

### 1.3 qq-bridge 值得抄的点

- 每会话一条队列 + **未读/已读水位**
- 8 秒攒批，不逐条惊动模型
- 唤醒条件表：@ / 昵称 / 关键词 / 提问 / 概率 / 戳
- **唤醒频率上限**（每分钟 1 次、每小时 12 次）
- 快照带时间字段（本地时刻 + 距今多久）、已读水位、「你看到的不是全部」
- 发送节流：空格分条、条间随机停顿、每分钟/每小时上限

它不适用的一点：qq-bridge 是「常驻 agent + 模型用工具决定何时睡/何时说」，我们主包是「拉一窗跑一次」，所以**模型驱动的部分不抄**，只抄渠道侧的判定、缓冲、限流、快照。

## 2. 目标与非目标

**目标**

- 行为可预测：给定事件流和配置，提交序列是确定的（随机部分可注入）
- 有状态、有限流：diving / active / 退场，跑图次数有硬上限
- 消息不丢：未提交的消息一直留在缓冲区，直到被提交或超出容量
- 可测试：核心逻辑纯函数，事件流可回放
- 配置化：所有阈值都在 yaml 里，带边界钳制

**非目标**

- 不做常驻模型 / `wait_for_messages`
- 不改 `miaoli_bot`、不改 `BaseChannel` 协议
- 不搬 qq-bridge 的 MCP 工具集（戳一戳、表情包等已有子插件负责）

## 3. 总体架构

```
QQ 事件
  │  on_message（白名单 / 去回声）
  ▼
Buffer            每会话：未读队列、已读水位、消息时间
  │
  ▼
SocialState       每会话：diving / active / 退场 + 唤醒理由 + 限流账本
  │
  ▼
Scheduler         单 asyncio 任务，tick 1s：超时检查 → 唤醒判定 → 限流 → 提交
  │  提交（每会话最多一个在途窗）
  ▼
就绪区 → please_run_graph() → 主包跑图
  │
  ▼
Delivery          分条、条间停顿、发送上限、失败回退
  │  发送结果
  ▼
reply() → SocialState.on_replied()（推进水位 / 状态迁移）
```

模块落点：

| 模块 | 路径 | 替换谁 |
| --- | --- | --- |
| Buffer | `core/buffers/message_queue.py` | `thread_backlog.py` |
| SocialState | `core/social/state.py` | `followups` + `rolled_at` |
| WakePolicy | `core/social/policy.py` | `main.py` 里的判定分支 |
| Scheduler | `core/social/scheduler.py` | `watch_until_quiet` / `submit_window` / `self.tasks` |
| Delivery | `core/delivery/` | `qq_channel.reply()` 里的一部分 |
| 快照组装 | `core/delivery/snapshot.py` | `recent_chat_limit` 那段 |

## 4. Buffer

```python
@dataclass
class MessageEntry:
    seq: int            # 会话内自增
    thread_id: str
    user_id: str
    user_name: str
    text: str
    at: float           # monotonic，用于攒批/静默判断
    wall_time: str      # 本地时钟，用于快照时间字段
    addressed: bool     # 就地算好的「有没有证据冲我来的」

@dataclass
class SessionBuffer:
    unread: Deque[MessageEntry]     # 未提交
    delivered_seq: int              # 已读水位
    last_message_at: float          # 最后一条消息时间
    last_submit_at: float           # 最后一次提交时间
    last_reply_at: float            # 最后一次成功发言时间
```

- 每条消息只进一次 `unread`，提交时整段取走并从队列移除；**消息不会被提交两次**。
- `delivered_seq` 只在 `reply()` 成功后推进到本窗最后一条的 `seq`；失败不推进。
- 容量：每会话 `unread` 上限 `buffer_limit: 50`，超限丢最旧的「未寻址」消息，全部寻址时允许超限并打一次日志（现状逻辑保留）。
- 水位/队列都在进程内，重启清空（与现状一致，文档写明）。

## 5. SocialState

### 5.1 状态

| 状态 | 含义 | 行为 |
| --- | --- | --- |
| `diving` | 潜水，平时状态 | 只有命中「必须回」的唤醒条件才进 active 并提交 |
| `active` | 聊天中 / 跟随 | 回复成功后只是留在聊天中；模型调 `qq_channel_listen` 才开跟随窗口。跟随里消息跳过 `chance`，安静 `follow.merge_quiet_seconds` 后按窗口 `probability` 决定接不接；受 `follow.*` 限流、回复冷却与窗口时长约束；`follow.enable: false` 时工具不可用 |
| `retreating` | 退场中（可选，默认不开） | 说一句退场话后回 diving |

### 5.2 转移表

| 从 | 条件 | 到 | 动作 |
| --- | --- | --- | --- |
| diving | 命中 addressed（@ / 昵称 / 私聊） | active | 立即可提交（受限流） |
| diving | 命中关键词 / 引用 / 提问 / 戳 | active | 同上（按权重排队） |
| diving | 未命中，摇中 `chance` 且过冷却 | active | 提交一窗 |
| active | 模型调 `qq_channel_listen` 开窗后又有未读消息 | active | 安静 `follow.merge_quiet_seconds` 后按窗口概率决定接不接，接了才提交一窗（受 `follow.min_interval_seconds` / `follow.reply_cooldown_seconds` / 每分/每时上限约束） |
| active | 活跃超过 `active_max_minutes`(随机 15~30) | retreating / diving | 可选取场话，否则直接回 diving |
| active | 冷场 `idle_minutes`(6) | active | 默认**不**试探（配置可开：25% 概率试探一句） |
| 任意 | 被 @ / 被叫名字 | active | 重置活跃计时 |

### 5.3 active 的关键不变量

1. **一个会话同一时刻最多一个在途窗口**：提交后置 `in_flight`，`reply()` 或失败回调后清；在途期间新消息继续攒，不提交。
2. **普通会话说完话要等 `quiet`(8s) 静默**才评估下一次提交；**跟随中的会话用更长的 `follow.merge_quiet_seconds` 合并窗口**，连发的一串消息合并成一窗提交。
3. **跟随窗口由模型调工具开启**：`qq_channel_listen(minutes, probability)` 开、`off: true` 关；窗口内消息不走缓冲默认策略，每批消息只摇一次接话概率（摇不中只记录，下次一并看到）。回复完成或被叫都不再自动续窗口。
4. **所有提交都要过限流**（见 6.3），超限就攒着，不丢消息；跟随用 `follow.*` 自己的限流，普通窗口用 `social.*`。
5. **跟随不再按消息计数**：`followup_minutes` / `followup_messages` 两个配置项删除；跟随节奏由 `follow.*` 的时长、最小间隔与每分/每时上限控制。

### 5.4 状态持久化

首版进程内，重启清空；后续若要跨重启保留，走 `STATE` 共享容器落盘（单独 issue 再说）。

## 6. WakePolicy 与限流

### 6.1 唤醒理由与优先级

```python
class WakeReason(StrEnum):
    AT          = "at"          # @ 我 / @全体成员不算
    NAME        = "name"        # 叫昵称
    KEYWORD     = "keyword"     # 关键词族
    QUOTE       = "quote"       # 引用我的话
    QUESTION    = "question"    # 在问 AI
    POKE        = "poke"        # 戳一戳
    CHANCE      = "chance"      # 随机
    IDLE        = "idle"        # 冷场试探（可选）
    PROACTIVE   = "proactive"   # 主动开话题（可选，默认关）
```

同时命中多个时取优先级最高的作为 `wake_reason`（进快照，方便排查）。

### 6.2 判定输入

`is_addressed()` 保留（无状态事实判断），关键词/引用/提问/戳作为**附加判定**放在 `policy.py`，由配置开关控制。只对「这条消息本身」判定，不解析引用链（qq-bridge 也承认这块成本高）。

### 6.3 限流账本

每会话滑窗计数：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `max_submit_per_minute` | 1 | 每分钟最多提交几次 |
| `max_submit_per_hour` | 12 | 每小时最多提交几次 |
| `speak_cooldown_seconds` | 60 | 距上次成功发言的冷却 |
| `chance` | 0.05 | 潜水时随机唤醒概率 |
| `chance_cooldown_seconds` | 120 | 随机唤醒冷却（保留现有语义） |

超限不丢消息：留在 `unread`，下一个 tick 继续评估。

## 7. Scheduler

- 单个 `asyncio.Task`，`tick = 1.0s`，`on_load` 启动、`on_close` 取消。
- 每个 tick：过期清理（空会话）→ 状态超时检查 → 对每个会话评估「该不该提交」→ 提交（`please_run_graph()`）。
- 提交函数同步、无 `await`，天然互斥（沿用现在 `submit_window` 的互斥思路）。
- 就绪区满 / 已有该会话在途窗 / 就绪区里已有该会话 → 跳过，下个 tick 再来。
- 日志：每次提交打一行 `wake` 日志（会话、理由、条数、水位、限流余量），方便线上排查。

## 8. Delivery

- 分条规则不变：空行切分、去句号、`max_reply_chars=500` 硬上限（超限整条不发，保持现状）。
- 新增条间随机停顿：`burst_interval_min/max`（默认 1~3s），`long_gap_probability=0.1` 时用 `long_gap_min/max`（2.5~5s）。
- 新增发送上限：`max_send_per_minute=8`、`max_send_per_hour=60`；超限的条丢弃并记账（日志一行）。
- 同会话串行（现有 `await` 已保证），不同会话互不阻塞。
- 失败回退：语音失败回文字（现有）；文字发送失败不推进水位、本轮状态记为失败并按策略回 diving。

## 9. 快照组装（交给模型的正文）

沿用 `QQChannelMessage.to_content()` 的渲染，新增：

1. 每条消息前加 `[HH:MM:SS · 3分钟前]` 前缀。
2. 头部写「未读 N 条 / 已读水位 seq / 不是全部」。
3. 唤醒理由一行：`[唤醒理由：被 @]`。
4. 字数预算 `snapshot_max_chars=6000`：先装未读（最多 `unread_limit=30`），再装已读最近 `recent_limit=100` 里的若干条，装不下逐条丢并注明省略数。
5. 旧消息警告：最新一条超过 30 分钟时附一句「这是旧账，不要用秒回语气」。

## 10. 与主包的边界

| 主包接口 | 变化 |
| --- | --- |
| `drain()` | 从就绪区取窗，每个会话最多一个；取完清 `in_flight` 时机在 reply 之后 |
| `reply()` | 发送成功后调用 `social.on_replied(thread_id, seq)`：推进水位、更新 `last_reply_at`、切状态；失败调用 `on_failed()` |
| `please_run_graph()` | 提交时调用，行为不变 |
| `ON_AGENT_START/END` 注入插件 | 不变（`poke_ops` / `persona_ops` 不受影响） |

不变式：水位只前进；窗口不重复；同一会话提交串行。

## 11. 配置设计

```yaml
social:
  enabled: true
  buffer_limit: 50          # 每会话未读上限
  quiet: 8.0                # 静默窗口（被叫窗口攒批）
  chance: 0.05
  chance_cooldown_seconds: 120
  max_submit_per_minute: 1
  max_submit_per_hour: 12
  idle_minutes: 6
follow:                     # 跟随：模型调 qq_channel_listen 开窗后 消息跳过随机策略 安静合并、按概率接话
  enable: true
  duration_minutes: 10      # 窗口时长上限；实际时长由工具调用指定
  default_probability: 0.75 # 工具没给 probability 时用这个
  merge_quiet_seconds: 10   # 合并窗口：安静这么久才合并提交（连发并成一窗）
  reply_cooldown_seconds: 60  # 跟随中两次回复之间的冷却（忙碌群里防半分钟接一次话）
  min_interval_seconds: 3
  max_submit_per_minute: 2
  max_submit_per_hour: 30
  wake:
    at: true
    name: true
    keyword: false
    keyword_list: ["喵璃", "喵璃璃"]
    quote: false
    question: false
    poke: false
  idle_probe:
    enabled: false          # 冷场试探，默认关
    idle_minutes: 6
    probability: 0.25
  proactive:
    enabled: false          # 主动开话题，默认关
    idle_minutes: 30
    probability: 0.2
snapshot:
  max_chars: 6000
  unread_limit: 30
  recent_limit: 100
delivery:
  burst_interval_min: 1.0
  burst_interval_max: 3.0
  long_gap_probability: 0.1
  long_gap_min: 2.5
  long_gap_max: 5.0
  max_send_per_minute: 8
  max_send_per_hour: 60
submit:
  group_whitelist: []       # 保留
  at_only_in_group: false   # 保留
  nickname_variants: []     # 保留
  max_reply_chars: 500      # 保留
  recent_chat_limit: 8      # 并入 snapshot，读旧值兼容
  # followup_minutes / followup_messages 删除
  # quiet / chance / cooldown 迁到 social，旧字段读时映射 + 告警
```

兼容：旧 `submit.*` 字段读时映射到新位置并打一次废弃日志，`config.example.yaml` 同步更新。

## 12. 迁移计划

| 阶段 | 内容 | 可独立上线 | 回滚 |
| --- | --- | --- | --- |
| **P0** | 本设计评审 | — | — |
| **P1** | Buffer + 水位 + diving/active 骨架，先替换跟随窗口（普通消息只入队），行为最接近现在 | 是 | `social.enabled: false` 回旧逻辑（保留旧代码一个版本） |
| **P2** | WakePolicy + Scheduler 收敛，删 `watch_until_quiet` / `submit_window` / `self.tasks` | 是 | git revert |
| **P3** | Delivery 节流 + 快照时间字段 + 限流账本 | 是 | 配置关 |
| **P4** | 冷场试探 / 主动开话题（默认关） | 是 | 配置关 |

每个阶段一次提交，`0.15.0` 时合入；P1 上线后先用测试群跑一天，统计「消息数 : 提交次数」比例，确认不再一条一次。

## 13. 测试计划

- 单元
  - 状态转移表：diving→active→退场、@ 重置活跃计时
  - 水位：只前进、失败不推进
  - 限流：每分钟/每小时滑窗边界
  - 快照：字数预算、省略数、旧消息警告、时间前缀
  - 分条与条间停顿（注入随机源）
- 回放
  - `tests/replay/*.jsonl` 事件流（带时间戳），断言提交序列：`[(会话, 理由, 条数)]`
  - 至少覆盖：正常聊天、被 @、跟随式连续说话、冷场、限流触发、重启后空状态
- 线上
  - 测试群跑一天，日志统计：提交次数 / 消息数、每小时提交数、平均回复延迟
  - 验收：单条消息不再单独触发跑图；活跃群每小时最多 12 次提交

## 14. 风险

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 主包 `please_run_graph` 有隐式排队/合并语义 | 提交计数与实际跑图不一致 | P1 加日志对比，必要时在渠道侧串行 |
| 与 `poke_ops` / `persona_ops` 注入时机冲突 | 注入丢失 | 保持 `ON_AGENT_START` 挂载不变，P2 联调 |
| active 过长导致 `graph.atimeout` 被打满 | 回合超时 | 限制 active 时长 + 一次跑图一次 reply |
| 消息积压内存 | 进程内存增长 | 容量上限 + 空会话清理 |
| 配置迁移出错 | 启动失败 | 旧字段兼容映射 + 启动日志校验 |

## 15. 不做的事

- 不实现「模型常驻、自己 wait / 自己睡」的 qq-bridge 模式
- 不改 `miaoli_bot` 的图、接口、超时
- 不重写发送/语音/markdown 部分（只加节流层）
- 不把状态落盘（首版）

## 16. 落地差异（0.15.0 实际实现）

本节记录实现与上面设计稿不一致的地方，以代码为准。

| 设计稿 | 实际 | 原因 |
| --- | --- | --- |
| P1–P3 分阶段提交 | 合并为一次 0.15.0 提交，`social.enabled: false` 退化路径代替「保留旧代码一个版本」 | 跟随窗口语义本身要被替换，旧观察任务代码留着只会误导 |
| poke 唤醒 | 未实现，配置里也没有 poke 字段 | ncatbot 的戳一戳是 `PokeNotifyEventData`（notice 事件），当前只挂了 `on_message`；要接得先加 `on_notice` |
| 冷场试探 / 主动开话题 | 未实现 | 首版先保证不一条一次；需要额外的话题生成与调度，等稳定后再做 |
| 模型驱动 `wait` / `set_wake_config` | 不做 | 主包没有「模型常驻回合」，每次开窗就是一次独立跑图 |
| 配置平铺在 `submit.*` | 拆到 `social.*` / `snapshot.*` / `delivery.*`，`submit` 只留白名单与回复上限 | 三块职责不同，平铺难读也难迁移 |
| `recent_chat_limit` | `snapshot.unread_limit` + `snapshot.max_chars` | 同时限制条数与字数，避免一条长消息吃光预算 |
| 回放测试用 `tests/replay/*.jsonl` | `tests/test_replay.py` 用合成时钟驱动，事件用 fake 对象 | 事件对象依赖 ncatbot，纯逻辑层用 fake 更稳、跑得更快；语义等价的提交序列断言保留 |
| 私聊豁免「限流」 | 提交限流（`social.max_submit_*`、发言冷却）与发送频率 `delivery.max_send_*` 都豁免 | 私聊必须回，不该被攒批也不该被自己刷屏的账本吞掉 |
| active 只在发言后进入 | 被叫唤醒命中时也进入 active | 被叫之后的连续对话不该重新从潜水开始；否则接一句就断，观感很差 |
| 水位在 Delivery 里推进 | 在 `QQChannel.finish_reply()` 里推进（与 `SocialStore.on_reply_finished` 同一处） | 发送与状态收尾本来就在同一个 finally 里，拆开反而要跨层传状态 |

### 16.1 0.15.1 修正

| 设计稿 | 实际 | 原因 |
| --- | --- | --- |
| active 安静后自动跟一句 | 0.15.1 先默认关闭，0.16.0 改成独立 `follow.*`：被叫回复后进入跟随，消息下个 tick 直接提交 | 实测聊天中每段自然停顿都会开一窗，观感仍是「一条消息一次」；把跟随从缓冲策略里拆出来单独限流后，语义才清楚 |

### 16.2 0.16.0 跟随独立策略

| 设计稿 | 实际 | 原因 |
| --- | --- | --- |
| active 里消息仍走缓冲默认 `quiet`/`chance` 策略 | 跟随线程跳过缓冲默认策略：下个 tick 直接提交 | 跟随的语义是「正在跟人聊天」，不该再等 8 秒静默或摇随机 |
| 跟随只用 `social.speak_cooldown_seconds` 一个数 | 独立的 `follow.*` 配置（时长 / 最小间隔 / 每分 / 每时） | 跟随是另一套节奏，和普通消息的提交限流分开调，互不影响 |
| 被叫窗口也立刻提交 | 被叫窗口仍按 `quiet` 攒批；回复完成才进入跟随 | 先攒一下 @ + 后续消息，避免刚被 @ 就抢话，回复完再进入跟随接力 |

### 16.3 0.16.1 跟随合并窗口

| 设计稿 | 实际 | 原因 |
| --- | --- | --- |
| 跟随下消息「下个 tick 直接提交」 | 新增 `follow.merge_quiet_seconds`（默认 10 秒）：安静满这个时间才把这段时间的消息合并提交 | 连发的 @ / 刷屏会让每一轮跑图结束就立刻再开一窗，观感是「一直刷」；合并窗口把一串消息并成一窗，跑图次数显著下降 |
| 被叫窗口与跟随窗口用两套静默 | 跟随里被叫窗口也走 `follow.merge_quiet_seconds`，非跟随时才用 `social.quiet` | 只要处于跟随，节奏就该按跟随的统一窗口攒批 |

### 16.4 0.17.0 工具开窗

| 设计稿 | 实际 | 原因 |
| --- | --- | --- |
| 回复完成后自动进入跟随 | 改成模型调 `qq_channel_listen` 开关窗口 | 自动跟随总是「白送」一轮接力，模型没法按话题重要程度决定跟不跟、跟多久、接话多积极；桥渠道的 `qq_bridge_listen` 这套更可控 |
| 跟随里消息一律下个 tick 提交 | 每批消息按窗口 `probability` 摇一次，摇不中只记录 | 群里热闹时跟着每条都接话太吵；概率让模型自己表态「重要就 0.9、普通 0.75、不想插话 0.4」 |
| 跟随提示写在 system prompt | 每轮经 `human_injector` 注入临时 HumanMessage（`qq-follow` 段，含当前剩余时长与概率）；`human_injector` 不可用时退回 `prompts` 段 | 跟 `qq_bridge_reply` 一致：临时消息每轮重渲染、不落 checkpoint，系统提示词保持稳定不撞前缀缓存 |

### 16.5 0.17.1 / 0.17.2 发送路径收口

| 现象 | 实际 | 原因 |
| --- | --- | --- |
| 模型用 `send_message_to_qq` 把整段正文塞成一个气泡 | 同一会话的纯文本直接拒绝（返回帮助文本）；发往别的会话的纯文本按空行分条 | 分条、`send_budget`、发送频率与状态机收尾都挂在最终回复那条路上，工具发出去会全部绕过 |
| 私聊开着开着突然不理人 | 私聊 `send_pieces` 不再走 `SendGate` | 发送账本 8/分、60/时按会话算，活跃私聊很快打满；打满后整轮不发却推进水位，消息就丢了 |

其它确认一致的点：Buffer 上限只丢最旧的未寻址消息、水位只前进、发送成功才推进水位、提交闸门（静默 / 不在途 / 限流）、每秒 tick 的单调度任务、`ready` 每会话一条且满了下一 tick 再试。
