# 社会模拟演进设计（Society Simulation Evolution）

> 在已完成的 Phase 0–6（事件溯源底座 + agent loop + 论文三件套 + 前端 + 优化闭环）之上，
> 把小镇从「LLM 即兴表演的舞台」演进为「有生老病死、七情六欲、工作与追求的现实生活模拟」。
> 术语口径见 `CONTEXT.md`；架构决策见 `docs/adr/0001-layered-decision-architecture.md`。

## 0. 已拍板决策

| # | 决策 | 结论 |
|---|---|---|
| S1 | 决策分层 | **接受**：日常行为 90% 确定性结算，LLM 只做表达与人生决定（ADR-0001） |
| S2 | 人口规模 | **50–100 居民**（超出论文 25，L0–L2 必须更强、日志要早做 compaction） |
| S3 | 时间尺度 | **先做机制、节奏后定**：生命周期全部参数化，跑起来观察后再定节奏 |

## 1. 分层决策架构（ADR-0001 落地）

| 层 | 行为 | 执行者 | LLM | 频率 |
|---|---|---|---|---|
| L0 生命 | 衰老、健康衰减、需求衰减、情绪回归 | 确定性结算 | 否 | 每 tick |
| L1 生存规则 | 饿→吃饭、困→睡觉、病→就医、如厕 | 效用选择器 | 否 | 每 tick |
| L2 社会规则 | 班次到岗、消费扣款、工资结算、家庭照护 | 确定性 + 配置 | 否 | 每日/事件 |
| L3 表达 | 对话、表情、闲谈、问候 | LLM | 是 | 节流 + 预算 |
| L4 人生决定 | 换工作、结婚、立志、重大冲突处置 | LLM | 是 | 事件触发、低频 |

**成本账（50–100 人）**：现状每 tick 每 agent 一次 LLM（约 2.9 万次/游戏日 → 一年千万次）。
分层后目标：每居民每游戏日 ≤ 20 次（100 居民 ≈ 2000 次/日）。L0–L2 全程进事件日志，
因此「为什么吃饭、为什么上班、为什么没钱」仍可逐条审计；LLM 只出现在有叙事价值的地方。

**50–100 人的特殊约束**：
- 对话节流：保留现有 `last_speak_tick` 冷却，加每日 L3 配额与优先级队列（玩家对话 > 熟人 > 路人）。
- 日志量：100 人全量事件流会很大；severity 消费端过滤 + compaction 提前到 Phase 7 排期。
- 感知查询：`World.neighbors` O(n) 全扫在 100 人量级仍可行（1 万次距离/扫），暂不需空间索引。
- 高速跑年：**时间压缩模式**——speed 高于阈值时自动降频/关闭 L3/L4，只结算 L0–L2 与人口统计。

## 2. Agent 组件化（Phase 7 地基）

`Agent` 从 40+ 平铺字段改为薄壳 + 组件容器；现有字段按此迁移：

| 组件（新/改） | 收纳的现有字段 | 新增字段 |
|---|---|---|
| `Body`（新） | — | age, birthday, health, life_stage, alive |
| `Needs`（改） | needs, max_energy | 需求注册表（见 §4） |
| `Emotions`（新） | — | pad_valence, pad_arousal, pad_dominance, 七情标签 |
| `Wallet`（新） | — | money, income, expenses |
| `Career`（改） | profession, workplace, work_missed_ticks, work_forced | salary, shift, skills, 晋升线 |
| `Aspirations`（新） | daily_goals | lifelong_aspiration, yearly_goals |
| `Household`（新） | home | household_id, spouse_id, children_ids |
| `Relations`（改） | relations, addressed_waiting | 关系类型（家人/配偶/同事/仇人） |
| `Memory`（改） | memory | 分层：情节记忆 + 传记记忆（§7.4） |
| 行为瞬态 | sleeping/eating/… 全部瞬态 | 移入一个 `Activity` 状态机对象 |

**约束**：组件间不互相 import，通过事件（EventBus）与共享只读视图通信；`Agent` 只做组合。
迁移目标是行为不变、422 测试全绿——纯重构，不加功能。

## 3. 生命周期（生老病死）——参数化

### 3.1 日历时钟
`Clock` 增加日历层：`game_days / date(年-月-日) / season`，由 `tick * tick_duration` 换算，
`tick/game_seconds` 保持数值权威（Q26 不变）。日界（`world.tick` 跨天）触发每日结算。

### 3.2 可调参数（时间尺度后定的落地方式）

| 参数 | 含义 | 默认（先跑起来再调） |
|---|---|---|
| `seconds_per_day` | 一游戏日墙钟时长 | 现状 288 tick × 5 min |
| `days_per_year` | 一年多少游戏日 | 12（月）× 3 日 = 36 日/年起步 |
| `life_stage_thresholds` | 各阶段年龄界 | 婴儿 0–2 / 儿童 3–12 / 青年 13–30 / 中年 31–60 / 老年 61+ |
| `expected_lifespan` | 预期寿命（游戏年） | 72 |
| `birth_rate / death_rate` | 出生/死亡参数（保持人口均衡） | 由 optimizer 调 |
| `health_decay_by_age` | 衰老函数 | 青年后逐年加速 |

### 3.3 健康、疾病与死亡
- `Body.health` 0–100；每日结算按年龄衰老 + 营养（饱腹均值）+ 财富修正。
- 疾病：`lifecycle.illness` 事件（受伤/传染病/老年病），降低健康或衰减曲线，可愈（就医/休息）
  或不可愈（临终疾病）。
- 死亡：自然死亡（健康随年龄函数跌至 0，概率化）+ 意外死亡（低概率事件）。
  `lifecycle.death` → 继承结算 → 丧事（家庭/朋友参加）→ 全镇情绪冲击（§4 的冲击源）
  → 死者传记记忆封存。
- 出生：已婚/同居且年龄合宜 → 按 `birth_rate` 概率 `lifecycle.birth` → 新生儿入家庭，
  由家长照护（L2 家庭照护规则：喂食/陪伴满足婴儿需求）。

### 3.4 人口统计
前端新增人口面板：年龄金字塔、出生/死亡曲线、家庭结构；引擎侧 `metrics` 输出
`lifecycle.*` 聚合指标（见 §8）——这是 optimizer 调 `birth_rate/death_rate` 的 gate 信号。

## 4. 情绪（七情六欲之「七情」）

- **数值层**：PAD 三维连续值（valence 愉悦 / arousal 唤醒 / dominance 支配），
  每 tick 向基线回归；确定性函数，0 token。
- **标签层**：PAD 空间 → 七情标签投射（喜/怒/忧/思/悲/恐/惊），仅用于展示与 prompt 措辞，
  决策只用数值。
- **冲击源**（全部来自事件，可回放）：

| 事件 | 冲击（示例方向） |
|---|---|
| 被辱骂/被冷落（现有 relations 规则） | 愉悦↓ 唤醒↑ |
| 涨工资/实现日计划 | 愉悦↑ |
| 亲友死亡 | 愉悦↓↓ 支配↓（丧亲期，L1 行为改变：食欲/社交欲下降） |
| 需求长期无法满足（饿/穷/孤独） | 愉悦↓ 支配↓ |

- **下游影响**（情绪不只是数字）：
  1. 决策 prompt 注入当前情绪与七情标签（"你现在心情低落，说话可能更消极"）；
  2. 记忆检索权重加情绪一致性项（愤怒时更易想起负面记忆）；
  3. 互动概率修正（愤怒时更易冲突、愉悦时更易社交）。
- 事件：`emotion.change`（数值 + 触发事件 id + 七情标签）。

## 5. 需求（七情六欲之「六欲」）

`needs.py` 三维硬编码字段 → **需求注册表**（数据驱动，新增欲望不动代码）：

```python
@dataclass
class Need:
    key: str            # "hunger" / "thirst" / "rest" / "social" / "respect" / "meaning" ...
    tier: int           # 1 生理 / 2 安全 / 3 归属 / 4 尊重 / 5 自我实现
    decay_per_hour: float
    critical: float     # 低于此值进入 critical 档
    satisfied_by: str   # 行动 kind 或职业/消费条目
    stages: dict        # 可选：各生命阶段的不同衰减（婴儿 thirst 更快…）
```

- **分层满足**：tier 1–2 由 L1 效用选择器硬结算（现有 `lifecycle_forced_action` 升级为
  通用效用选择器：每 tick 算紧迫度 = (100-value)/critical 加权，选最紧迫可行行动）；
  tier 3–5 作为 L3/L4 的动机输入（LLM 决定「去找谁社交」「怎样赢得尊重」）。
- 现有 energy/satiety/stress 迁移为注册表前三条：hunger/rest/social；stress 拆成
  情绪维度（见 §4），不再与需求混放。

## 6. 经济与职业

### 6.1 职业定义（数据驱动）
```json
{"id": "baker", "name": "面包师", "salary_per_day": 120,
 "shift": [8, 17], "workplace": "bakery", "skills": ["baking"],
 "promotion_ladder": [{"title": "学徒", "skill_min": 0}, {"title": "师傅", "skill_min": 60}]}
```
现有「工作时段强制到岗」机制保留（L2），但到岗不再只是义务：日结时发工资
（`economy.earn`），技能随工作日增长，技能达线触发晋升判定（L4，LLM 参与）。

### 6.2 消费与市场
- 日结消费：吃饭/房租/兴趣消费从钱包扣款（`economy.spend`）；现有「吃饭恢复饱腹」的
  状态机增加前置条件——钱包够付饭钱（不够则饿着，L1 允许选择更便宜的食物或求助）。
- 市场：商品/价格集合（`data/market.json`），起步静态；后期动态供需交给 optimizer
  平行评估调参。
- **社会分层涌现**（本阶段最值钱的产物）：工资差异 + 消费差异 → 贫富分化 →
  没钱求助/借债/偷窃/离开小镇 → 居民间新的互动素材与叙事。

## 7. 志向与家庭

### 7.1 志向树
三层：**终身志向**（identity 内新增字段，如「成为全镇最好的面包师」）→ **年度目标**
（L4 每年开局 LLM 生成，如「攒 5000 元」）→ **日计划**（现有 `daily_goals` 机制复用，
生成 prompt 注入志向与年度目标上下文）。
志向驱动 L3/L4 的非生理行为：练技能、攒钱、求爱、创业；志向变更（达成/放弃/转向）
是重大人生事件，进 `career.aspiration_change` 类事件。

### 7.2 家庭 Household
- 家庭单位：`household_id + 住所 + 成员`；婚姻由关系系统升级而来（好感度达阈值 + 双方
  L4 决定 + `family.marry` 事件）；生育按 §3.3；离婚/分居作为冲突结果（L4）。
- 照护规则（L2）：家长定时满足婴儿/儿童需求（喂食/送学/陪伴），长辈失能时由成年子女
  照护——这是「生老病死」跨代闭环的关键。
- 继承：`lifecycle.death` → 钱包/住所向家庭成员转移（无家庭则入小镇公共基金）。

### 7.3 传记记忆（支撑「一生」的时间跨度）
- 现有 `MemoryStream`（80 条、情节记忆）作为**工作/情节层**保留；
- 新增**传记记忆**：反思机制定期把高重要性情节压缩成「人生大事」（结婚、生子、改行、
  重大冲突），跨年保留、容量独立（如 100 条）。
- 检索时两层合并打分；传记记忆权重随情节记忆年龄衰减而上升。
- 死亡后传记记忆封存为「人生记录」，供前端家谱视图与后人口述引用（丧礼致辞素材）。

## 8. 事件与指标

### 8.1 新事件命名空间（`event_types.py` 扩展，schema_version 升版）

| 命名空间 | 事件 |
|---|---|
| `lifecycle.*` | `lifecycle.age_up` / `lifecycle.illness` / `lifecycle.birth` / `lifecycle.death` |
| `need.*` | `need.change`（需求值/紧迫度，L1 选择依据） |
| `emotion.*` | `emotion.change`（PAD 数值 + 七情标签 + 触发事件） |
| `economy.*` | `economy.earn` / `economy.spend` / `economy.trade` |
| `career.*` | `career.promote` / `career.hire` / `career.quit` |
| `family.*` | `family.marry` / `family.divorce` / `family.inherit` |

### 8.2 客观指标（喂 optimizer gate，扩展 `metrics.py`）

- 人口学：年龄金字塔、出生率/死亡率、平均寿命、死因分布
- 经济：基尼系数、贫困率（钱包 < 3 日开销）、失业率
- 幸福：需求满足度均值、情绪 valence 均值、丧亲期人数
- 涌现：社交网络密度、跨家庭互动率、志向达成率

## 9. 分阶段路线

| 阶段 | 内容 | 改动文件 | 验收 |
|---|---|---|---|
| **Phase 7** | 时钟日历化 + Agent 组件化纯重构 + 日志 compaction | `clock.py`、`agent.py` 拆 `agents/components/`、`event_bus.py` | 行为不变、测试全绿、日历事件正确 |
| **Phase 8** | 需求注册表 + 效用选择器 + 情绪系统 | `needs.py`、`interaction.py`、新 `emotions.py` | 饿→吃饭等由 L1 解释；`emotion.change` 可查；情绪入 prompt/检索 |
| **Phase 9** | 生命周期：年龄/阶段/健康/出生/死亡 + 人口面板 | 新 `lifecycle.py`、`clock.py`、`metrics.py`、前端 | 生老病死闭环可观测；人口均衡可调 |
| **Phase 10** | 经济：职业对象/钱包/消费/市场 | 新 `economy.py`、`career.py`、`data/market.json` | 上班赚钱吃饭花钱；贫困涌现（求助/借贷） |
| **Phase 11** | 志向树 + 家庭/婚姻/继承 + 传记记忆 | `plan.py`、新 `household.py`、`memory.py` | 志向驱动行为；婚丧嫁娶、世代更替 |
| **Phase 12** | 涌现社会：节日/流言/社会事件 + 时间压缩模式 | `triggers.py`、`runtime.py` | 高速跑年可稳定运行；社会事件自然涌现 |

## 10. 风险与开放问题

1. **LLM 预算纪律**：L3 对话是最大成本项；预算超限降级策略（现有 `budget.py`）需按
   「玩家对话优先」重排优先级。
2. **婴儿代理问题**：新生儿是否做完整 agent（记忆/LLM）？建议儿童期前用简化状态机 +
   家长代理照护，青年起才启用完整 L3/L4，否则 100 人含婴幼成本翻倍。
3. **死亡引发的记忆一致**：其他居民对死者的记忆如何衰减（思念/遗忘曲线），需在 Phase 9
   定稿，避免「全镇永远悼念」或「转天就忘」两种失真。
4. **经济平衡**：物价/工资初值极易失衡（全员饿死或全员富翁）；起步用静态参数 +
   optimizer 平行评估护栏，动态供需留到 Phase 12。
5. **回放语义**：L0–L2 确定性保证审计回放成立；L3/L4 沿用 Q25 边界（优化对照走平行评估）。
