// 시안이 있는 화면 위에 뜨는 '회의 시안' 바꾸는 줄(11/21 8번 묶음). 팀원이 시안 보기를 켰을 때만 보인다
import { Link } from 'react-router-dom'
import { draftDef, pickDraft, useDraft, useDraftsOn, type DraftKey } from './drafts.ts'

function DraftSwitch({ draftKey }: { draftKey: DraftKey }) {
  const on = useDraftsOn()
  const value = useDraft(draftKey)
  if (!on) return null
  const def = draftDef(draftKey)
  const picked = def.options.find((o) => o.value === value) ?? def.options[0]
  return (
    <div className="draft-switch" role="region" aria-label={`회의 시안: ${def.title}`}>
      <span className="draft-switch-title">회의 시안 · {def.title}</span>
      <div className="segmented small" role="group" aria-label={`${def.title} 시안 고르기`}>
        {def.options.map((o) => (
          <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => pickDraft(draftKey, o.value)}>
            {o.label}
          </button>
        ))}
      </div>
      <span className="draft-switch-note muted">{picked.note}</span>
      <Link to="/drafts" className="draft-switch-link">
        모든 시안
      </Link>
    </div>
  )
}

export default DraftSwitch
