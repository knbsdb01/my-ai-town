import { useEffect, useRef, useState } from 'react'
import { updateAgent } from '../api'
import type { AgentDetail } from '../api'
import { zh } from '../zh'

interface EditAgentDialogProps {
  detail: AgentDetail
  onClose: () => void
  onSaved: (d: AgentDetail) => void
}

const HOME_IDS = ['home_01', 'home_02', 'home_03', 'home_04', 'home_05']

const WORKPLACE_IDS = ['cafe', 'library', 'clinic', 'workshop']

export function EditAgentDialog({ detail, onClose, onSaved }: EditAgentDialogProps) {
  const [name, setName] = useState(detail.name)
  const [identity, setIdentity] = useState(detail.identity)
  const [language, setLanguage] = useState(detail.language)
  const [maxEnergy, setMaxEnergy] = useState(String(detail.needs.max_energy))
  const [home, setHome] = useState(detail.needs.home)
  const [profession, setProfession] = useState(detail.profession)
  const [workplace, setWorkplace] = useState(detail.workplace)
  const [interests, setInterests] = useState(detail.interests.join('，'))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const timerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    }
  }, [])

  function flashSaved() {
    setSaved(true)
    if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    timerRef.current = window.setTimeout(() => setSaved(false), 2000)
  }

  async function handleSave() {
    const me = Number(maxEnergy)
    if (!Number.isFinite(me) || me < 80 || me > 120) {
      setError(zh.editAgent.maxEnergyError)
      return
    }
    setSaving(true)
    setError(null)
    try {
      // 阶段 B/C/D：仅改体力上限/家/职业/工作地点/兴趣（人格字段未变）→ clear_memory=false 保留记忆；
      // 改名字/背景/语言（无论是否同时改其他）→ 默认清记忆。
      const clearMemory =
        name !== detail.name || identity !== detail.identity || language !== detail.language
      const interestsList = interests
        .split(/[,，、]/)
        .map((s) => s.trim())
        .filter((s) => s.length > 0)
      const resp = await updateAgent(
        detail.id,
        { name, identity, language, max_energy: me, home, profession, workplace, interests: interestsList },
        false,
        clearMemory,
      )
      if (!resp.agent) {
        throw new Error(resp.error || '保存失败：服务端未返回居民信息')
      }
      onSaved(resp.agent)
      flashSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  async function handleReset() {
    if (!window.confirm('恢复默认人设将清空记忆，确定？')) return
    setSaving(true)
    setError(null)
    try {
      const resp = await updateAgent(detail.id, undefined, true)
      if (!resp.agent) {
        throw new Error(resp.error || '恢复默认失败：服务端未返回居民信息')
      }
      setName(resp.agent.name)
      setIdentity(resp.agent.identity)
      setLanguage(resp.agent.language)
      setMaxEnergy(String(resp.agent.needs.max_energy))
      setHome(resp.agent.needs.home)
      setProfession(resp.agent.profession)
      setWorkplace(resp.agent.workplace)
      setInterests(resp.agent.interests.join('，'))
      onSaved(resp.agent)
      flashSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="edit-dialog-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="edit-dialog" role="dialog" aria-label="编辑居民">
        <h2>编辑居民 · {detail.name}</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void handleSave()
          }}
        >
          <div className="edit-field">
            <label htmlFor="edit-name">名字</label>
            <input
              id="edit-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              disabled={saving}
            />
          </div>
          <div className="edit-field">
            <label htmlFor="edit-identity">背景故事</label>
            <textarea
              id="edit-identity"
              rows={4}
              value={identity}
              onChange={(e) => setIdentity(e.target.value)}
              disabled={saving}
            />
          </div>
          <div className="edit-field">
            <label htmlFor="edit-language">语言</label>
            <select
              id="edit-language"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              disabled={saving}
            >
              <option value="zh">中文</option>
              <option value="en">英文</option>
            </select>
          </div>
          <div className="edit-field">
            <label htmlFor="edit-max-energy">{zh.editAgent.maxEnergy}（80-120）</label>
            <input
              id="edit-max-energy"
              type="number"
              min={80}
              max={120}
              step={1}
              value={maxEnergy}
              onChange={(e) => setMaxEnergy(e.target.value)}
              disabled={saving}
            />
          </div>
          <div className="edit-field">
            <label htmlFor="edit-home">{zh.editAgent.home}</label>
            <select
              id="edit-home"
              value={home}
              onChange={(e) => setHome(e.target.value)}
              disabled={saving}
            >
              <option value="">{zh.editAgent.noHome}</option>
              {HOME_IDS.map((hid) => (
                <option key={hid} value={hid}>
                  {zh.needs.hut}（{hid}）
                </option>
              ))}
            </select>
          </div>
          <div className="edit-field">
            <label htmlFor="edit-profession">{zh.editAgent.profession}</label>
            <input
              id="edit-profession"
              type="text"
              value={profession}
              onChange={(e) => setProfession(e.target.value)}
              disabled={saving}
            />
          </div>
          <div className="edit-field">
            <label htmlFor="edit-workplace">{zh.editAgent.workplace}</label>
            <select
              id="edit-workplace"
              value={workplace}
              onChange={(e) => setWorkplace(e.target.value)}
              disabled={saving}
            >
              <option value="">{zh.editAgent.noWorkplace}</option>
              {WORKPLACE_IDS.map((wid) => (
                <option key={wid} value={wid}>
                  {zh.workplaceNames[wid] ?? wid}（{wid}）
                </option>
              ))}
            </select>
          </div>
          <div className="edit-field">
            <label htmlFor="edit-interests">{zh.editAgent.interests}</label>
            <input
              id="edit-interests"
              type="text"
              value={interests}
              onChange={(e) => setInterests(e.target.value)}
              disabled={saving}
            />
          </div>
          <p className="edit-hint">{zh.editAgent.hint}</p>

          {error && <div className="edit-error">{error}</div>}
          {saved && <div className="edit-saved">已保存</div>}

          <div className="edit-actions">
            <button
              type="button"
              className="btn-ghost"
              onClick={() => void handleReset()}
              disabled={saving}
            >
              恢复默认
            </button>
            <span className="edit-actions-right">
              <button type="button" className="btn-ghost" onClick={onClose} disabled={saving}>
                取消
              </button>
              <button type="submit" className="btn" disabled={saving}>
                {saving ? '保存中…' : '保存'}
              </button>
            </span>
          </div>
        </form>
      </div>
    </div>
  )
}
