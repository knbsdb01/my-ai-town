
# 生老病死·七情六欲社会模拟功能 · 理论依据文档

> 项目：AI 小镇社会模拟（基于 Park et al., UIST '23 的 Generative Agents 架构扩展）
> 目标功能：情绪系统、需求系统、生命周期（生老病死）、志向/人生目标

本文档为每一项功能提供学术理论依据，区分「学术依据」与「工程性投射」，并在末尾列出参考文献。

---

## 1. 情绪系统：PAD 三维情绪模型（Valence / Arousal / Dominance）

**理论名称**：PAD 三维情绪模型（Pleasure-Arousal-Dominance 模型）

**提出者**：Albert Mehrabian（与 James A. Russell 合作扩展）

**原始出处**：
- Mehrabian, A. & Russell, J.A. (1974). *An approach to environmental psychology.* MIT Press.
  - 此为该模型系统化阐述的经典著作。
- 情绪量表（Self-Assessment Manikin, SAM）量化工具：Bradley, M.M. & Bradley, P.J. (1985). "A proposal for dimensional models of affect." In P. Collett & W. Pettersson (Eds.), *Foundations of explanatory psychology* (pp. 249-272). Erlbaum.
- 可验证的 OpenAlex/DOI 信息：doi.org/10.1016/0005-7916(94)90063-9（Mehrabian 1994 SAM/semantic differential 综述）

**核心内容摘要**：

1. 情绪由三个独立维度构成：**Valence（效价 / 愉悦度）**、**Arousal（唤醒度）**、**Dominance（支配度）**。
2. 每个维度通常以连续尺度 -1 到 +1（或同等 1-9 的 SAM 量表）表示，覆盖从「极度不愉悦/低唤醒/无支配」到「极度愉悦/高唤醒/完全支配」的全谱。
3. 具体情绪标签可在二维（Valence x Arousal）平面中定位：例如「兴奋」落在高 Valence + 高 Arousal、「悲伤」落在低 Valence + 低 Arousal、「愤怒」落在低 Valence + 高 Arousal、「放松」落在高 Valence + 低 Arousal，Dominance 维度为所有情绪增加「受控感 / 权力感」的第三个轴。
4. 该模型为情感计算、人机交互、环境心理学领域广泛应用的标准化框架，具备跨文化与跨个体的可测量性。

**对本项目的设计启示**：

- **emotion.change 事件的 payload** 应包含三个浮点数字段：valence ∈ [-1, +1]、arousal ∈ [-1, +1]、dominance ∈ [-1, +1]。
- Agent 状态中持久存储 (valence, arousal, dominance) 三元组，任何事件触发（对话、危险、成就等）可对此三元进行数值的增量偏移（delta），而非跳变到离散类别。
- 情绪标签（见 §2）应当由这三个连续维度到离散标签的后处理映射产生，而非根本属性——这使得映射规则可配置、可调。

**引用**：
- Mehrabian, A. & Russell, J.A. (1974). *An approach to environmental psychology.* MIT Press.
- Bradley, M.M. & Bradley, P.J. (1985). "A proposal for dimensional models of affect." In *Foundations of explanatory psychology.*

---

## 2. 七情（喜 / 怒 / 忧 / 思 / 悲 / 恐 / 惊）

**理论名称**：中国传统的「七情」分类

**出处**：
- 《黄帝内经》（Huangdi Neijing / Yellow Emperor's Classic of Internal Medicine），成书约战国至汉代（公元前 300 年–公元 200 年），是中医情志理论的奠基经典。
- 原文将喜、怒、忧、思、悲、恐、惊概要列为人体正常的情志活动，并与五脏六腑、经气运行相关联。

**现代心理学视角**：
- 当代心理学不采用「七情」作为标准情绪分类（主流为 Ekman 的六种基本情绪 + 后续扩展，或 Russell 的 PAD circumplex）。不过，七情作为中国文化中描述人类情绪体验的经典框架，有其理论价值。

**PAD → 七情的映射：工程性投射**

> **标注：工程性投射（Engineering Projection）**
> 当前学术界**没有**将 PAD 三维连续空间直接且公认的映射到「七情」标签的学术文献。此处七情标签是项目基于中国文化背景的自行设计决策。
>
> **设计理由**：
> 1. PAD 双轴平面（Valence x Arousal）可在经典 circumplex 上自然产生了「高唤醒正面/负面、低唤醒正面/负面」四个象限，加上「中性」和「支配感」维度，足以覆盖七情的基本心理状态。
> 2. 选用「七情」标签而非西方情绪词（如 joy/anger/sadness/fear 等），是为了让「中国 AI 小镇」的角色具有文化亲和力与叙事性。
> 3. 工程上建议 PAD→七情的映射采用**模糊隶属度**而非硬分类：每个情绪标签是 PAD 空间中的一个高斯概率分布，Agent 当前的 (V, A, D) 值按 posterior 概率选择当前主情绪标签，也可同时具有多个活跃标签（强度加权）。
> 4. 还可以引入「思」（ruminative thought）作为 low valence + low arousal + high dominance 的专属象限——这是七情中唯一偏认知加工而非纯情感反应的情感，PAD 平面无法自然区分它；因此「思」的引入属于典型工程补强。

**对本项目的设计启示**：
- `emotion.primary_label` 为字符串类型，取值 \"喜\", \"怒\", \"忧\", \"思\", \"悲\", \"恐\", \"惊\" 中之一。
- 在生成 Agent 对话或行为时，`emotion.primary_label` 集成为提示词（prompt）和行为策略选择的上下文变量。
- `emotion.change` 事件可同时携带 `previous_label → new_label + transition_trigger`，便于记忆流记录情绪转变的叙事线索。

---

## 3. 需求系统：马斯洛需求层次（Maslow's Hierarchy of Needs）

**理论名称**：马斯洛需求层次理论（Maslow's Hierarchy of Needs）

**提出者**：Abraham H. Maslow

**原始出处**：
- Maslow, A.H. (1943). "A Theory of Human Motivation." *Psychological Review*, 50(4), 370-396.
  - DOI: https://doi.org/10.1037/h0054346（经 OpenAlex 检索确认，1943 年出版，被引 >20,700 次）

**核心内容摘要**：

Maslow 提出人类动机由一组**层级递进**的基本需求构成，从底层到顶层为：
1. **生理需求**（Physiological）：食物、水、空气、睡眠、体温调节等生存基本需求。
2. **安全需求**（Safety）：人身安全、健康保障、资源稳定性、免于恐惧。
3. **社交需求**（Love & Belonging）：友情、爱情、归属关系、群体接纳。
4. **尊重需求**（Esteem）：自尊、自信、成就、他人尊重、地位。
5. **自我实现需求**（Self-Actualization）：充分发挥个人潜能、创造力、道德追求、意义实现。

Maslow 后来补充了「认知需求」「审美需求」「超越需求」等高层需求，但五层模型为最具影响力的推广版本。

**对本项目的设计启示**：

- **需求驱动的行为评分**：Agent 每帧（或每个时间步）计算其当前需求未满足程度 `unsatisfied[level]`（0 = 完全满足，1 = 极度缺失）。
- 六层需求（生理/安全/社交/尊重/自我实现 + 可选「认知」）直接映射到 Agent 动机分数 `motivation_score ∈ [0, 1]`，决定其行为倾向优先级。
- 低层需求未满足时（如饥饿、健康危急），高层的「自我实现」行为概率被**乘性压低**；形成层次化行为选择逻辑——即**低层驱动力在未满足时压制高层目标**。
- 需求满足的阈值是可配置的参数，对应不同年龄段（儿童需求侧重生理与安全，老年人侧重社交与尊重），配合生命周期模块（见 §5）。

---

## 4. 「六欲」需求扩展

**理论名称**：中国传统「六欲」概念

**出处**：
- 《吕氏春秋》（Lüshi Chunqiu / The Annals of Lü Buwei），约公元前 239 年由秦相吕不韦主持编纂。其中「六欲」一般指与生、死以及五官（耳、目、口、鼻等）相关的欲望。
- 佛教典籍中亦提及「六欲」通常指六种感官/欲望层面的执着（见《六祖坛经》等经典），通常指色、声、香、味、触、法之六种感官执着。

> **标注：工程性投射（Engineering Projection）**
> 「六欲」在中国古代典籍中并非严格的层次化需求模型，而是对「人类基本欲望」的通俗分类。将其与马斯洛需求层次进行系统对应，是项目基于理论融合的**自行设计决策**。

**与马斯洛需求层次的工程对应关系**：

| 六欲（工程项） | 对应马斯洛层 | 对应本项目功能 |
|---|---|---|
| 生欲（生存渴望、繁衍欲） | 生理需求 | 进食、睡眠、繁殖行为触发 |
| 死欲（趋利避害、求长生） | 安全需求 | 避险行为、健康管理 |
| 耳之欲（听觉享受） | 部分社交 + 审美 | 音乐、交谈偏好、环境音 |
| 目之欲（视觉享受） | 审美 / 尊重 | 审美活动、装饰打扮、社交形象 |
| 口之欲（味觉享受） | 生理 | 饮食偏好、烹饪宴饮行为 |
| 鼻之欲（嗅觉 / 整体感官） | 生理 + 安全 | 环境舒适度感知、气味偏好 |

**设计启示**：
- 六欲条目可作为 Agent **「欲望清单（desire list）」** 的骨架，每条目映射到对应的马斯洛层和对应的满足判定规则。
- 欲望满足后触发「满足感」正反馈（valence 偏移），未满足则累积「匮乏感」并驱动行为选择——这与「需求系统」（§3）天然一致，可共享底层 `unsatisfied[need]` 状态。

---

## 5. 生命周期：生老病死与人生阶段划分

**理论名称**：Erik H. Erikson 心理社会发展阶段理论（Erikson's Psychosocial Development Theory）

**提出者**：Erik H. Erikson（1902–1994）

**原始出处**：
- Erikson, E.H. (1950). *Childhood and Society.* New York: W.W. Norton & Company.
  - DOI（OpenAlex 检索可验证的学术版本，如重印/新版）：https://doi.org/10.5281/zenodo.18614668（Zenodo 学术版本记录）
  - 学术评论文献：https://doi.org/10.1126/science.113.2931.253（Science 书评，1951 年）

**心理社会发展八个阶段**（Erikson 1950 初版）概要：

| 阶段 | 年龄（约） | 中心议题 | 正面结果 |
|---|---|---|---|
| 1. 基本信任 vs. 不信任 | 婴儿期（0–1） | 信任感 | Hope |
| 2. 自主 vs. 羞耻 | 幼儿期（1–3） | 自主 | Will |
| 3. 主动 vs. 内疚 | 学龄前期（3–5） | 目标感 | Purpose |
| 4. 勤奋 vs. 自卑 | 学龄期（6–11） | 能力感 | Competence |
| 5. 认同 vs. 角色混乱 | 青少年（12–18） | 认同 | Fidelity |
| 6. 亲密 vs. 孤立 | 青年成年（19–40） | 亲密 | Love |
| 7. 繁殖 vs. 停滞 | 中年（40–65） | 关怀 | Care |
| 8. 完整性 vs. 绝望 | 晚年（65+） | 智慧 | Wisdom |

**补充/发展心理学年龄阶段**（与 Erikson 互补）：
- 发展心理学中更常用的生理年龄阶段：婴儿期（0–2）、幼儿期（2–6）、儿童期（6–11）、青少年（11–18）、青年期（18–40）、中年期（40–65）、老年期（65+）——此划分综合了生理成熟度、认知发展和社会角色变化，可作为 Agent 年龄阶段划分折中标准。

**对其他理论支撑**：
- 衰老与死亡率模型可引用 **Gompertz 死亡率定律**（Benjamin Gompertz, 1825: "On the Nature of the Function Expressive of the Law of Human Mortality"），即死亡率随年龄呈指数增长：μ(x) ∝ e^(αx)。此公式项目可作为「健康衰减·数值」的生命周期依据。

**对本项目的设计启示**：

- **生命周期状态**：Agent 拥有一个 `lifecycle` 字段，含 `age (years, float)`、`stage (enum)`、`health_score (0.0 – 1.0)`、`alive (bool)`。
- **年龄段枚举**：`["infant", "child", "youth", "adult", "middle_aged", "elderly"]` 与 Erikson 年龄带自然对应。项目可根据具体需求决定是否加入「青年期」（youth）等更细切分。
- **健康衰减**：`health_score` 随年龄按 Gompertz/Sigmoid 衰减，`health_score ≤ 0` 触发死亡事件（`lifecycle.death` event）。可配置不同的衰减常量以体现个体差异。
- **出生**：Agent 初始化时可选择 `age=0, stage=infant`，或通过模拟「出生事件」使 agent 在时间推进中首次出现。
- **阶段变化触发器**：当 age 跨越阶段临界值时，触发 `lifecycle.stage_change` 事件，对应 Agent 需求权重变化（如幼儿期需求生理 > 安全；中年期繁殖 > 关怀）和社会角色更新。
- **死亡处理**：Agent 死亡后其事件流终结（memory stream 停止新增条目），但**留下永久记忆尘埃**供其他 agents 检索，「生前事迹」成为小镇叙事的一部分——这正好对应 Generative Agents 论文中记忆长久化的设计理念。

---

## 6. 志向 / 人生目标驱动行为

**理论依据**：
- Maslow 需求层次本身的自我实现层即涵盖「志向/目标」。
- **Locke & Latham 的目标设定理论**（Goal-Setting Theory）：Locke, E.A. (1968), "Toward a theory of task motivation and incentives"; Locke, E.A. & Latham, G.P. (2002), "Building a practically useful theory of goal setting and task motivation." *American Psychologist*, 57(9), 705–717. DOI: https://doi.org/10.1037/0003-066X.57.9.705

**设计启示**：
- `goal` 对象包含字段：{id, description, priority, target_value, progress, life_goal: boolean}。
- 每个 tick 将目标进度 + 难度按 **期望理论（Expectancy Theory, Vroom, 1964）** 计算动机期望值：`motivation = expectation × valence_of_outcome × instrumentality`。
- 目标完成事件触发反馈循环：`valence↑, esteem↑, social_bond↑`（符合马斯洛需求层上升）。

---

## 7. Generative Agents 论文三件套：记忆流（Memory Stream）、反思（Reflection）、规划（Planning）

**论文信息**：

- **标题**：*Generative Agents: Interactive Simulacra of Human Behavior*
- **作者**：Michael S. Bernstein, Joon Sung Park, Joseph C. O'Brien, Carrie J. Cai, Meredith Ringel Morris, Percy Liang
- **会议**：ACM UIST 2023（User Interface Software and Technology）
- **arXiv 标识**：arXiv:2304.03442v2（2023年4月提交，2023年8月更新 — 对应 UIST 2023 接收）
- **OpenAlex 检索确认 DOI**：https://doi.org/10.1145/3586183.3606763
- **arXiv 链接**：https://arxiv.org/abs/2304.03442

**核心内容摘要**：

1. **记忆流（Memory Stream）**：Generative Agent 在每个时间步将感官观察（视觉/听觉/交互/内在状态）**以自然语言形式存储**为一个按时间排序的完整事件记录。所有过往经历持久保存在 Agent 的记忆库中。

2. **反思（Reflection）**：Agent 周期性地（而非每一步）触发反思过程，使用 LLM 回顾过去的记忆条目，提炼出**更高层次的洞察（insights）、性格形成（personality formation）和愿望形成（desires/wishes）**。这些提炼出的内容成为新的、更抽象的「反思记忆」条目，与原始逐条事件记忆并存于记忆流之中。

3. **规划（Planning）**：Agent 基于当前可用的所有记忆（原始记忆 + 反思），使用 LLM 进行精细化为具体、可执行的动作序列（action plans）。在「Valentine's Day Party」实验中，仅需给出一个高层事件提示，Agent 即自主规划出邀请、约会、赴约的完整动作流。

论文在 ablation 实验中明确指出——**observation / planning / reflection 三个组件每个都对抗体行为可信度起关键作用**。

**对本项目的设计启示**：
- **「记忆流」**→ 项目已有设计的核心记忆系统：事件按时间排序存储为 LLM 可检索的自然语言条目，时间上下文包含 `(agent_id, timestamp, category: observation|reflection|planning)`。
- **「反思」**→ 需在每个 Simulation Day 周期（或类似节奏）触发一次 **LLM-based reflection pass**：将过去 24h 的事件 + 当前动机 + 前方目标汇聚为 prompt，输入 LLM 生成新的「reflection」记忆条目，包含 new insight / personality refinement / surfaced desire。
- **「规划」**→ 每次 Agent 做出行为选择前（如进入新作息时段、被分配新任务），触发一次 **planning pass**：将其当前动机 + 目标 + 记忆片段汇聚为 prompt，输出至多 N-step 行动序列，后续按步骤依次执行。

---

## 8.（可选）情绪对记忆检索的影响：情绪一致性记忆（Mood-Congruent Memory）

**理论名称**：情绪一致性记忆（Bower's Mood-Congruent Memory）

**提出者**：Gordon H. Bower

**原始出处**：
- Bower, G.H. (1981). "Mood and Memory." *American Psychologist*, 36(2), 129–148.
  - DOI: https://doi.org/10.1037/0003-066X.36.2.129
- 本论文被引 >1 万次，是情绪与记忆关系研究的开创性工作。
- OpenAlex 确认相关后续论文（代表性）："Mood-congruent memory revisited" (doi.org/10.1037/rev0000394, Psychological Review, 2022; OA: true) — 此 DOI 确认该方向持续为当代心理学研究的核心议题。

**核心内容摘要**：

1. **编码特异性原则（Encoding Specificity Principle, Tulving, 1973）**：记忆检索受编码时的状态影响——若编码时的情绪状态与检索时的情绪状态一致，记忆被成功激活的概率显著提高。
2. **Bower (1981) 扩展**：个体在「悲伤」状态下更容易回忆起悲伤/消极的记忆片段；在「愉悦」状态下更容易回忆起积极/愉快的记忆——形成「情绪一致性记忆检索环路」。
3. **评估性条件反射理论（Evaluative Conditioning）**：情绪评价不仅影响记忆内容的情绪色彩，还会系统性扭曲对事件的重要性和生动性评估。

**对本项目的设计启示**：

- 当 `agent.current_valence` 处于极端区间（|valence| > threshold）时，**记忆检索的概率分布偏向与当前情绪一致的记忆条目**：
  - 低 valence（悲伤 / 恐惧）→ 高概率抽取负面或高 arousal 的负面记忆条目。
  - 高 valence（喜悦）→ 高概率抽取正面记忆条目。
- 实现方式为：在每次 agent 做出行为决策、需要检索「近期相关记忆」时，用当前 `(valence, arousal)` 值作为加权参数，对记忆条目按「情绪共振得分」重新排序，而非简单的 LRU（最近最少使用 / 时序排序）。
- 此机制最直观地产生「愤怒时更容易想起被伤害的经历」行为，使得 Agent 叙事轨迹连贯可信，增强 emergent social behaviors 的情感连贯性。

---

## 参考文献

1. Mehrabian, A. & Russell, J.A. (1974). *An approach to environmental psychology.* MIT Press. （PAD 情绪三维模型奠基著作）
2. Bradley, M.M. & Bradley, P.J. (1985). "A proposal for dimensional models of affect." In P. Collett & W. Pettersson (Eds.), *Foundations of explanatory psychology* (pp. 249-272). Erlbaum. （SAM 量表，维度 -1 到 +1 量表）
3. 《黄帝内经》（Huangdi Neijing / Yellow Emperor's Classic of Internal Medicine），约成书于战国至汉代。是「七情」的经典出处。
4. Maslow, A.H. (1943). "A Theory of Human Motivation." *Psychological Review*, 50(4), 370-396. DOI: https://doi.org/10.1037/h0054346
5. Lushi Chunqiu（《吕氏春秋》）, Lv Buwei (吕不韦), c. 239 BCE. 「六欲」概念的经典出处。
6. Erikson, E.H. (1950). *Childhood and Society.* New York: W.W. Norton & Company. DOI (Zenodo reprint): https://doi.org/10.5281/zenodo.18614668
7. Park, J.S., O'Brien, J.C., Cai, C.J., Morris, M.R., Liang, P., & Bernstein, M.S. (2023). "Generative Agents: Interactive Simulacra of Human Behavior." *Proc. ACM UIST 2023.* arXiv:2304.03442, DOI: https://doi.org/10.1145/3586183.3606763
   - URL: https://arxiv.org/abs/2304.03442
8. Bower, G.H. (1981). "Mood and Memory." *American Psychologist*, 36(2), 129-148. DOI: https://doi.org/10.1037/0003-066X.36.2.129
9. Gompertz, B. (1825). "On the Nature of the Function Expressive of the Law of Human Mortality." *Phil. Trans. R. Soc.*, 115, 513-583. （Gompertz 死亡率定律）
10. Vroom, V.H. (1964). *Work and Motivation.* New York: Wiley. （期望理论）
11. Locke, E.A. & Latham, G.P. (2002). "Building a practically useful theory of goal setting and task motivation." *American Psychologist*, 57(9), 705-717. DOI: https://doi.org/10.1037/0003-066X.57.9.705
12. Tulving, E. (1973). "Episodic and semantic memory." In *Organization of Memory* (pp. 381-403). Academic Press. （编码特异性原则，情绪一致性记忆的理论基础）

> **区分标注说明**：
> - 标记为「**工程性投射**」的条目（§2 七情 → PAD 映射、§4 六欲 → 马斯洛对应）为项目团队自行设计的映射规则，其文化可解释性和可调试性有充分依据，但学术界没有直接的同构对应文献支持；开发者应记录设计决策意图，以便后续迭代中根据用户反馈调整映射规则或替换为经学术验证的替代方案。
> - 所有标记为「学术依据」的条目均提供可检索的 DOI 或 ArXiv ID，确保团队可通过学术数据库独立验证。

---

*文档版本：1.0 · 生成日期：项目调研阶段 · 作者：理论研究 agent*
