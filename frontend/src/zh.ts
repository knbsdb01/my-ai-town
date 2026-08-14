// 轻量字符串表：界面显示层文案集中管理（中文化，不做语言切换）。
// 注意：协议值不改——player/ai/speak/move 等选项值、命令名（set_clock 等）、
// agent_id、字段名均为协议值，只改显示层文案。
export const zh = {
  tick: '回合',
  playPanel: {
    kind: '类型',
    player: '玩家',
    ai: 'AI',
    sourceId: '来源',
    speak: '说话',
    move: '移动',
    text: '内容',
    x: 'X',
    y: 'Y',
    errSourceId: '请填写来源',
  },
  injection: {
    commandLabels: {
      set_clock: '设置时钟',
      set_world_state: '设置世界状态',
      direct_agent: '指令居民',
      set_agent_memory: '设置记忆',
      spawn_agent: '生成居民',
      remove_agent: '移除居民',
      set_llm_override: '覆盖模型',
      submit_report: '提交报告',
    } as Record<string, string>,
    idemPlaceholder: '留空即可（幂等键）',
  },
  api: {
    getFailed: '获取',
    postFailed: '提交',
    putFailed: '提交',
    failed: '失败：',
  },
  observation: {
    tokens: 'tokens',
  },
  needs: {
    energy: '体力',
    satiety: '饱腹',
    stress: '压力',
    sleeping: '😴 睡觉中',
    home: '家',
    noHome: '（无）',
    hut: '小屋',
  },
  editAgent: {
    maxEnergy: '体力上限',
    home: '家',
    noHome: '（无）',
    hint: '修改名字/背景/语言将清空该居民的旧记忆；仅改体力上限、家、职业、工作地点或兴趣则保留记忆。',
    maxEnergyError: '体力上限须在 80-120 之间',
    profession: '职业',
    workplace: '工作地点',
    noWorkplace: '（无）',
    interests: '兴趣（逗号分隔）',
    noInterests: '（无）',
  },
  workplaceNames: {
    cafe: '咖啡馆',
    library: '图书馆',
    clinic: '诊所',
    workshop: '工坊',
    home_01: '小屋',
    home_02: '小屋',
    home_03: '小屋',
    home_04: '小屋',
    home_05: '小屋',
  } as Record<string, string>,
  eventLog: {
    tick: '回合',
  },
  render: {
    action: '行动',
  },
}
