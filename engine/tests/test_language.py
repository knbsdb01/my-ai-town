"""语言阶段 1/1.5：Agent.language 属性 + persona 前缀（含语言跟随指令与称呼约束）
+ 5 处 prompt 注入 + 玩家语言检测/标记 + 旧 schema 兼容。"""
import json

from engine.agents.agent import Agent
from engine.agents.demo import PERSONAS, build_demo_world
from engine.agents.dialogue import _dialogue_prompt
from engine.agents.interaction import build_action_prompt, world_tick_interactive
from engine.agents.persona import build_persona_prompt
from engine.agents.plan import plan_daily
from engine.agents.reflect import reflect
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse, MockLLMClient
from engine.memory.memory import Memory
from engine.server.runtime import _detect_language, TownRuntime


def _agent(language="zh", name="测试", identity="背景", plan=""):
    return Agent(agent_id="x", name=name, identity=identity, plan=plan, x=0, y=0, language=language)


# ---------- Agent.language 字段 ----------

def test_agent_default_language_is_zh():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    assert a.language == "zh"


def test_agent_language_explicit_en():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0, language="en")
    assert a.language == "en"


# ---------- build_persona_prompt ----------

def test_persona_prompt_zh_format_and_instruction():
    a = _agent(language="zh", name="测试", identity="总是快乐又好奇")
    p = build_persona_prompt(a)
    assert p.startswith("你是测试。总是快乐又好奇。")
    assert "你的母语是中文" in p
    # F1：强化的玩家语言跟随指令
    assert "必须使用玩家正在使用的语言回复" in p
    assert "若玩家说英语，你必须用英语回复" in p
    assert "text 字段用与玩家一致的语言书写" in p
    # F2：称呼约束（中文名，禁英文代号）
    assert "禁止使用英文代号" in p


def test_persona_prompt_en_format_and_instruction():
    a = _agent(language="en", name="Test", identity="always happy")
    p = build_persona_prompt(a)
    assert p.startswith("You are Test. always happy.")
    assert "native language is English" in p
    # F1：强化的玩家语言跟随指令
    assert "MUST reply in the language the player is currently using" in p
    assert "if the player speaks Chinese, you must reply in Chinese" in p
    assert "if the player speaks English, reply in English" in p
    # F2：称呼约束（禁裸 agent id）
    assert "never use raw agent IDs" in p


def test_persona_prompt_old_schema_without_language_defaults_zh():
    """旧数据缺 language 字段（dataclass 默认）→ 中文 persona。"""
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=0, y=0)
    assert "你是测试。" in build_persona_prompt(a)
    assert "你的母语是中文" in build_persona_prompt(a)


# ---------- 5 处 prompt 构造点注入 ----------

def test_build_decide_prompt_contains_persona():
    a = _agent()
    p = a.build_decide_prompt(["I see y."], [])
    assert p.startswith("你是测试。背景。")
    assert "你的母语是中文" in p


def test_build_action_prompt_contains_persona():
    a = _agent()
    assert "你的母语是中文" in build_action_prompt(a, ["I see y."], [])
    assert build_action_prompt(a, ["I see y."], []).startswith("你是测试。背景。")


def test_dialogue_prompt_contains_persona():
    a = _agent()
    b = _agent(name="听者", identity="安静", plan="")
    p = _dialogue_prompt(a, b, [], [], opening=True)
    assert "你的母语是中文" in p
    assert p.startswith("你是测试。背景。")
    # listener 行保持原样（只是介绍对方，不需要语言指令）
    assert "You are talking to 听者. About them: 安静" in p


def test_plan_prompt_contains_persona(tmp_path):
    a = _agent()
    clock = Clock()
    clock.advance()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply='["have breakfast","chat"]')
        plan_daily(a, llm, bus, clock)
    prompt = llm.calls[0][0]["content"]
    assert "你的母语是中文" in prompt
    assert prompt.startswith("你是测试。背景。")


def test_reflect_prompt_contains_persona(tmp_path):
    a = _agent()
    a.memory.add(Memory("X likes cheese", 1, 1, importance=9.0))
    a.memory.add(Memory("X is lonely", 2, 2, importance=9.0))
    clock = Clock()
    clock.advance()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply='[{"insight":"X seeks company","statementIds":[0,1]}]')
        refs = reflect(a, llm, bus, clock, threshold=10.0)
    assert len(refs) == 1
    prompt = llm.calls[0][0]["content"]
    assert "你的母语是中文" in prompt
    assert "Statements about you:" in prompt


def test_en_agent_prompt_uses_english_persona():
    a = _agent(language="en", name="Test", identity="grumpy")
    assert "native language is English" in build_action_prompt(a, ["I see y."], [])
    assert "native language is English" in a.build_decide_prompt(["I see y."], [])


# ---------- demo.py：PERSONAS / 加载 / spawn ----------

def test_builtin_personas_all_chinese_and_language_zh():
    assert len(PERSONAS) == 5
    for p in PERSONAS:
        assert p["language"] == "zh", p["id"]
        # 中文名 + 中文 identity（与 town.json 保持一致）
        assert any('\u4e00' <= ch <= '\u9fff' for ch in p["name"]), p["id"]
        assert any('\u4e00' <= ch <= '\u9fff' for ch in p["identity"]), p["id"]


def test_build_demo_world_spawns_language_zh():
    world, agents = build_demo_world()
    assert [a.language for a in agents] == ["zh"] * 5
    assert [a.name for a in agents] == [p["name"] for p in PERSONAS]


def test_load_old_schema_without_language_defaults_zh(tmp_path):
    """旧 schema（缺 language 字段）→ 默认 zh。"""
    old = tmp_path / "old.json"
    old.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "旧人", "identity": "旧身份", "plan": "p",
                    "x": 1, "y": 1}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(old))
    assert agents[0].language == "zh"
    assert agents[0].name == "旧人"


def test_load_content_language_field_is_respected(tmp_path):
    """新 schema 显式给 language="en" → 不回落 zh。"""
    new = tmp_path / "new.json"
    new.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "En", "identity": "i", "plan": "p",
                    "x": 1, "y": 1, "language": "en"}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(new))
    assert agents[0].language == "en"


# ---------- 阶段 1.5：玩家语言跟随（F1）----------

def test_player_speak_language_detection():
    """_detect_language：含任意 CJK 字符 → zh，否则 → en。"""
    assert _detect_language("Hi, how are you?") == "en"
    assert _detect_language("你好，最近怎么样？") == "zh"
    assert _detect_language("Mixed 中文 sentence") == "zh"
    assert _detect_language("") == "en"
    assert _detect_language(None) == "en"


def test_player_speak_heard_language_marker(tmp_path):
    """玩家发言注入 heard 时带语言标记：英文 → 'said in English'，中文 → 'said in Chinese'。"""
    world, agents = build_demo_world(1)
    clock = Clock()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        runtime = TownRuntime(agents=agents, world=world, clock=clock,
                              llm=MockLLMClient(), bus=bus)
        runtime.submit_input("player", "p1", "speak", text="Hello there")
        assert "p1 said in English: 'Hello there'" in runtime.town.agents["lucky"].heard
        runtime.town.agents["lucky"].heard.clear()
        runtime.submit_input("player", "p1", "speak", text="你好呀")
        assert "p1 said in Chinese: '你好呀'" in runtime.town.agents["lucky"].heard


# ---------- 阶段 1.5 二次修复：行为层双保险（F1）----------

def test_action_prompt_english_player_gets_english_instruction():
    """heard 含英文玩家条目 → 行为指令区切换为英文版强指令 + 示例。"""
    a = _agent()
    a.heard.append("player-1 said in English: 'Hi'")
    p = build_action_prompt(a, ["I see y."], [])
    assert "The player just spoke to you in English" in p
    assert '{"action":"speak","target":"player-1","text":"I run a small shop in town."}' in p


def test_action_prompt_chinese_player_keeps_chinese_instruction():
    """heard 含中文玩家条目 → 保持原中文指令区，不含英文强指令。"""
    a = _agent()
    a.heard.append("player-1 said in Chinese: '你好'")
    p = build_action_prompt(a, ["I see y."], [])
    assert "The player just spoke" not in p
    assert "Choose ONE action. Reply with JSON only, one of:" in p


def test_action_prompt_english_player_via_obs():
    """真实 tick 场景：heard 已被 perceive 消费进 obs → 经 obs 的 'I heard:' 条目仍切换英文指令区。"""
    a = _agent()
    obs = ["I am 测试 at (0.0, 0.0).", "I heard: player-1 said in English: 'Hi'"]
    p = build_action_prompt(a, obs, [])
    assert "The player just spoke to you in English" in p


class _SeqLLM:
    """按顺序返回固定回复的 mock（记录调用次数与 prompt）。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.prompts = []

    def chat(self, messages, **params):
        self.prompts.append(messages[0]["content"])
        r = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


def test_english_player_cjk_output_triggers_one_retry(tmp_path):
    """玩家说英文 + agent 首答中文 → 重试一次，用第二次英文结果；LLM 共调用 2 次。"""
    world = World(20, 20)
    a = _agent()
    a.x, a.y = 5.0, 5.0
    a.heard.append("player-1 said in English: 'Hi'")
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = _SeqLLM([
            '{"action":"speak","target":"player-1","text":"你好朋友"}',
            '{"action":"speak","target":"player-1","text":"Nice to meet you"}',
        ])
        world_tick_interactive([a], world, bus, llm, clock)
    assert llm.calls == 2
    assert "IMPORTANT: You replied in Chinese" in llm.prompts[1]
    speaks = [e for e in iter_events(str(tmp_path / "e.jsonl")) if e.type == "agent.speak"]
    assert speaks and speaks[0].payload["text"] == "Nice to meet you"


def test_no_english_player_no_retry(tmp_path):
    """玩家说中文（或没说话）+ 中文回复 → 不触发英文重试，LLM 只调用 1 次。"""
    world = World(20, 20)
    a = _agent()
    a.x, a.y = 5.0, 5.0
    a.heard.append("player-1 said in Chinese: '你好'")
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = _SeqLLM(['{"action":"speak","target":"player-1","text":"你好朋友"}'])
        world_tick_interactive([a], world, bus, llm, clock)
    assert llm.calls == 1
