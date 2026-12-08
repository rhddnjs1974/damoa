// 과목 통합 노트(12/4 김범수 교수님 면담 '단권화', 12/5 팀 회의·최재원 선택 docs/meeting-2026-12-05.md 5절)
// 과목 첫 화면. 학기 노트 하나가 단원별로 이어지고(주차 제목 없음), 위에서 시험 범위(전체, 중간, 기말)를 고르면 그 범위 단원만 보인다.
// 12/7: 범위 아래 주차 버튼을 누르면 그 주차 자료에서 나온 문단만 보인다(단원 구조는 그대로).
// 버튼 없이 정리된다: 처음 열 때, 새 자료가 들어왔을 때 새 자료가 들어간 단원만 다시 쓴다(지난 학기 과목은 '새 자료 더하기'로).
// 오른쪽 칸: 고른 문단의 출처, 고른 부분을 AI와 고치기(반영한 글만 남음), 단어장, 수식 모음.
// 문단은 직접 고치거나 바깥 AI 답을 붙여 넣을 수 있고, 고친·붙여 넣은 문단은 다시 정리해도 남는다
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { recordRelatedOpen } from '../api/enrich.ts'
import {
  addBlock,
  chatBlock,
  deleteBlock,
  editBlock,
  getEarlier,
  getNotes,
  setRanges,
  writeNote,
  type ChatTurn,
  type CourseNote,
  type EarlierMaterial,
  type FileSource,
  type NoteBlock,
  type NoteSection,
  type NoteSource,
  type NoteTerm,
  type RangeKey,
} from '../api/notes.ts'
import { isRunning, runAuto } from './autoRunner.ts'
import { LinkMarksContext } from './linkMarks.ts'
import { MAX_ITEMS, rangeSection, sourceWeeks, weekSection } from './noteView.ts'
import PdfFigures from './PdfFigures.tsx' // 12/8 문단 옆 PDF 그림
import './notes.css'

const KIND_LABEL: Record<string, string> = {
  lecture: '강의 자료',
  note: '필기',
  assignment: '과제',
  other: '자료',
  recording: '녹음',
}
const IMPORTANCE: Record<string, string> = {
  high: '높음',
  mid: '중간',
  low: '낮음',
}
const RANGE_LABEL: Record<RangeKey, string> = { midterm: '중간', final: '기말' }

type View = 'all' | RangeKey
type PanelTab = 'sources' | 'chat' | 'terms' | 'more'

function weeksText(a: number | null, b: number | null): string {
  if (a === null) return ''
  return b === null || b === a ? `${a}주` : `${a}~${b}주`
}

function when(iso: string): string {
  const d = new Date(iso)
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}`
}

function sourceText(s: NoteSource): string {
  if (s.kind === 'external_ai') {
    const [, m, d] = s.at.split('-')
    return `외부 AI 답 · ${Number(m)}/${Number(d)} 붙여넣음`
  }
  const parts = [KIND_LABEL[s.kind] ?? '자료']
  if (s.week !== null) parts.push(`${s.week}주`)
  if (typeof s.page === 'number') parts.push(`${s.page}쪽`)
  if (s.time) parts.push(s.time)
  if (s.kind === 'recording' && s.importance) parts.push(`출제 암시 ${IMPORTANCE[s.importance]}`)
  if (s.emphasis) parts.push('강조 표시')
  return parts.join(' ')
}

// 같은 파일·쪽·시각은 한 번만
function uniqueSources<T extends NoteSource>(list: T[]): T[] {
  const seen = new Set<string>()
  return list.filter((s) => {
    const key = s.kind === 'external_ai' ? 'ext' : `${s.file_id}|${s.page ?? ''}|${s.time ?? ''}|${s.kind}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}


function escapeRe(w: string): string {
  return w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function Marked({ text }: { text: string }) {
  const marks = useContext(LinkMarksContext)
  const words = marks?.words.filter((w) => w.length >= 2) ?? []
  if (!marks || words.length === 0) return <>{text}</>
  const re = new RegExp(`(${[...words].sort((a, b) => b.length - a.length).map(escapeRe).join('|')})`, 'gi')
  const parts = text.split(re)
  return (
    <>
      {parts.map((part, i) => {
        const word = i % 2 === 1 ? words.find((w) => w.toLowerCase() === part.toLowerCase()) : undefined
        if (!word) return part
        return (
          <button
            key={i}
            type="button"
            className="nt-linkword"
            title={`'${word}'이(가) 나온 다른 과목 자료 보기`}
            onClick={(e) => {
              e.stopPropagation()
              marks.onWord(word, e.currentTarget.getBoundingClientRect())
            }}
          >
            {part}
          </button>
        )
      })}
    </>
  )
}

// 시험 대비 화면 안에 넣을 때(12/7): 범위·주차는 바깥 화면이 정하고, 목차·옆 칸 없이 고른 문단 아래 출처·AI와 고치기를 띄운다
export type NotesEmbed = {
  range: [number, number] | null // 시험 범위(null이면 학기 전체)
  week: number | null // 주차별 보기
  empty: ReactNode // 보일 단원이 없을 때(쓰는 중이 아니면) 대신 그릴 것
  outside?: string // 노트 끝에 적을 말(예: 범위 밖 주차는 넣지 않았어요)
}

function useNarrow(px: number): boolean {
  const query = `(max-width: ${px}px)`
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = () => setNarrow(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [query])
  return narrow
}

function Badges({ block }: { block: NoteBlock }) {
  if (block.badges.length === 0) return null
  return (
    <div className="nt-badges">
      {block.badges.map((b, i) =>
        b.kind === 'recording' ? (
          <span key={i} className="nt-tag nt-tag-rec">
            녹음에서 강조 · 출제 암시 {IMPORTANCE[b.importance]}
          </span>
        ) : b.kind === 'note_emphasis' ? (
          <span key={i} className="nt-tag nt-tag-emph">
            {b.weeks.length > 0 ? `${b.weeks.join('·')}주 ` : ''}필기에서 강조 · 형광펜·밑줄
          </span>
        ) : b.kind === 'note_only' ? (
          <span key={i} className="nt-tag nt-tag-note">
            {b.weeks.length > 0 ? `${b.weeks.join('·')}주 ` : ''}필기로 더해짐 · 강의 자료에 없음
          </span>
        ) : (
          <span key={i} className="nt-tag nt-tag-none">
            근거 없음 · 자료에서 확인하지 못한 문장
          </span>
        ),
      )}
    </div>
  )
}

function Block({
  block,
  selected,
  onSelect,
  onAsk,
  onRef,
  invalidate,
}: {
  block: NoteBlock
  selected: boolean
  onSelect: () => void
  onAsk: (selection: string) => void
  onRef: (sectionId: string) => void
  invalidate: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(block.text)
  const [picked, setPicked] = useState<{ text: string; top: number; left: number } | null>(null)
  const textRef = useRef<HTMLParagraphElement>(null)
  const save = useMutation({
    mutationFn: () => editBlock(block.id, draft),
    onSuccess: () => {
      setEditing(false)
      invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: () => deleteBlock(block.id),
    onSuccess: invalidate,
  })
  // 문단 안에서 글을 끌어 고르면 바로 위에 'AI와 고치기' 단추를 띄운다(12/5 드래그 대화)
  const onPick = () => {
    const sel = window.getSelection()
    const p = textRef.current
    if (!sel || sel.isCollapsed || !p || !p.contains(sel.anchorNode) || !p.contains(sel.focusNode)) {
      setPicked(null)
      return
    }
    const text = sel.toString().trim()
    if (!text) return setPicked(null)
    const r = sel.getRangeAt(0).getBoundingClientRect()
    const box = p.getBoundingClientRect()
    setPicked({ text, top: r.top - box.top - 34, left: Math.max(0, Math.min(r.left - box.left, box.width - 170)) })
  }
  const rec = block.badges.some((b) => b.kind === 'recording')
  const emph = block.badges.some((b) => b.kind === 'note_emphasis')
  const noteOnly = block.badges.some((b) => b.kind === 'note_only')
  const cls = `nt-block${rec ? ' nt-rec' : emph ? ' nt-emph' : noteOnly ? ' nt-note' : ''}${block.origin !== 'ai' ? ' nt-mine' : ''}${selected ? ' nt-selected' : ''}`
  const sources = uniqueSources(block.sources)
  return (
    <div className={cls} onClick={() => !editing && onSelect()}>
      <Badges block={block} />
      {editing ? (
        <div className="nt-edit" onClick={(e) => e.stopPropagation()}>
          <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={4} aria-label="문단 고치기" />
          <div className="nt-actions">
            <button type="button" className="primary" disabled={save.isPending || !draft.trim()} onClick={() => save.mutate()}>
              저장
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(false)
                setDraft(block.text)
              }}
            >
              그만두기
            </button>
          </div>
          {save.error && <p className="status status-error">{save.error.message}</p>}
        </div>
      ) : (
        <div className="nt-text-wrap">
          <p className="nt-text" ref={textRef} onMouseUp={onPick} onKeyUp={onPick} onTouchEnd={() => window.setTimeout(onPick, 50)}>
            <Marked text={block.text} />
          </p>
          {picked && (
            <button
              type="button"
              className="nt-pick"
              style={{ top: picked.top, left: picked.left }}
              onMouseDown={(e) => e.preventDefault()}
              onClick={(e) => {
                e.stopPropagation()
                onAsk(picked.text)
                setPicked(null)
              }}
            >
              고른 부분 AI와 고치기
            </button>
          )}
        </div>
      )}
      {!editing && <PdfFigures sources={block.sources} text={block.text} />}
      {block.refs.length > 0 && (
        <div className="nt-sources">
          {block.refs.map((r) => (
            <button
              key={r.section_id}
              type="button"
              className="nt-chip nt-chip-ref"
              onClick={(e) => {
                e.stopPropagation()
                onRef(r.section_id)
              }}
            >
              &apos;{r.title}&apos; 단원 참고
            </button>
          ))}
        </div>
      )}
      <div className="nt-block-foot">
        {sources.length > 0 && (
          <span className="nt-chip">
            출처 {sources.length}
            {sources[0].kind !== 'external_ai' && sources[0].week !== null ? ` · ${sources[0].week}주` : ''}
            {sources.length > 1 ? ' 외' : ''}
          </span>
        )}
        {block.edited && <span className="nt-chip nt-chip-mine">{block.edit_via === 'chat' ? 'AI와 고침' : '내가 고침'}</span>}
        {block.origin === 'user' && <span className="nt-chip nt-chip-mine">내가 씀</span>}
        {!editing && (
          <span className="nt-actions nt-block-actions">
            <button
              type="button"
              className="link-button"
              onClick={(e) => {
                e.stopPropagation()
                setDraft(block.text)
                setEditing(true)
              }}
            >
              고치기
            </button>
            <button
              type="button"
              className="link-button"
              onClick={(e) => {
                e.stopPropagation()
                onAsk('')
              }}
            >
              AI와 고치기
            </button>
            <button
              type="button"
              className="link-button"
              disabled={remove.isPending}
              onClick={(e) => {
                e.stopPropagation()
                if (window.confirm('이 문단을 지울까요? AI가 쓴 문단은 새 자료가 들어와 단원을 다시 쓰면 새로 생길 수 있습니다.'))
                  remove.mutate()
              }}
            >
              지우기
            </button>
          </span>
        )}
      </div>
    </div>
  )
}

// 12/6 박해용 '단원마다 AI 답 붙여넣기·직접 쓰기가 있어 불편, 버튼 하나로': 노트 위 버튼 하나로 열고 단원을 고른다
function AddBlock({
  sections,
  initial,
  onClose,
  invalidate,
}: {
  sections: NoteSection[]
  initial: string | undefined
  onClose: () => void
  invalidate: () => void
}) {
  const [origin, setOrigin] = useState<'pasted' | 'user'>('pasted')
  const [sectionId, setSectionId] = useState(initial ?? sections[0]?.id ?? '')
  const [text, setText] = useState('')
  const section = sections.find((s) => s.id === sectionId)
  const add = useMutation({
    mutationFn: () => addBlock(sectionId, text, origin),
    onSuccess: () => {
      setText('')
      onClose()
      invalidate()
    },
  })
  return (
    <div className="nt-edit nt-add">
      <div className="nt-add-head">
        <div className="nt-scopes" role="radiogroup" aria-label="넣을 글">
          {(
            [
              ['pasted', 'AI 답 붙여넣기'],
              ['user', '직접 쓰기'],
            ] as const
          ).map(([k, label]) => (
            <button key={k} type="button" role="radio" aria-checked={origin === k} className={origin === k ? 'active' : ''} onClick={() => setOrigin(k)}>
              {label}
            </button>
          ))}
        </div>
        <label>
          넣을 단원{' '}
          <select value={sectionId} onChange={(e) => setSectionId(e.target.value)}>
            {sections.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="muted">
        {origin === 'pasted'
          ? `ChatGPT·Claude 같은 바깥 AI에서 받은 답을 붙여 넣으면 '${section?.title ?? ''}' 단원 끝에 '외부 AI 답'으로 들어갑니다.`
          : `'${section?.title ?? ''}' 단원 끝에 내가 쓴 문단으로 들어갑니다.`}
      </p>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={5}
        aria-label={origin === 'pasted' ? 'AI 답 붙여넣기' : '직접 쓰기'}
      />
      <div className="nt-actions">
        <button type="button" className="primary" disabled={add.isPending || !text.trim() || !sectionId} onClick={() => add.mutate()}>
          넣기
        </button>
        <button type="button" onClick={onClose}>
          그만두기
        </button>
      </div>
      {add.error && <p className="status status-error">{add.error.message}</p>}
    </div>
  )
}

function Earlier({ items }: { items: EarlierMaterial[] | undefined }) {
  if (!items || items.length === 0) return null
  return (
    <div className="nt-earlier" aria-label="지난 학기 비슷한 자료">
      <span className="nt-earlier-head">지난 학기 비슷한 자료</span>
      {items.map((x) => (
        <Link
          key={x.file_id}
          to={`/files/${x.file_id}`}
          className="nt-earlier-item"
          title={`겹친 개념: ${x.shared.join(', ')}`}
          onClick={() => recordRelatedOpen(x.from_file_id, x.file_id)}
        >
          {x.course_name ?? '과목 없음'} · {x.term_name} · {x.filename}
        </Link>
      ))}
    </div>
  )
}

function RangeEditor({ courseId, note, onDone }: { courseId: string; note: CourseNote; onDone: () => void }) {
  const queryClient = useQueryClient()
  const r = note.ranges ?? {}
  const [v, setV] = useState({
    mf: String(r.midterm?.[0] ?? 1),
    mt: String(r.midterm?.[1] ?? 7),
    ff: String(r.final?.[0] ?? 9),
    ft: String(r.final?.[1] ?? 16),
  })
  const save = useMutation({
    mutationFn: () =>
      setRanges(courseId, {
        midterm: [Number(v.mf), Number(v.mt)],
        final: [Number(v.ff), Number(v.ft)],
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course-notes', courseId] })
      onDone()
    },
  })
  const ok = (a: string, b: string) => Number(a) >= 1 && Number(b) >= Number(a) && Number(b) <= 30
  const bad = !ok(v.mf, v.mt) || !ok(v.ff, v.ft)
  const num = (k: keyof typeof v, label: string) => (
    <input type="number" min={1} max={30} value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} aria-label={label} />
  )
  return (
    <span className="nt-range-edit">
      <label>
        중간 {num('mf', '중간 시작 주차')}~{num('mt', '중간 끝 주차')}주
      </label>
      <label>
        기말 {num('ff', '기말 시작 주차')}~{num('ft', '기말 끝 주차')}주
      </label>
      <button type="button" className="primary" disabled={bad || save.isPending} onClick={() => save.mutate()}>
        저장
      </button>
      <button type="button" onClick={onDone}>
        그만두기
      </button>
      {bad && <span className="status status-error">시작 주차가 끝 주차보다 늦을 수 없습니다(1~30주)</span>}
      {save.error && <span className="status status-error">{save.error.message}</span>}
    </span>
  )
}

function SourceRow({ s }: { s: NoteSource }) {
  if (s.kind === 'external_ai') return <li className="nt-src">{sourceText(s)}</li>
  return (
    <li className="nt-src">
      <Link to={`/files/${s.file_id}`} className="nt-src-head" title={s.filename}>
        {sourceText(s)} · {s.filename}
      </Link>
      {'quote' in s && typeof (s as { quote?: string }).quote === 'string' && (
        <span className="nt-src-quote">&ldquo;{(s as { quote?: string }).quote}&rdquo;</span>
      )}
    </li>
  )
}

function ItemSources({ list }: { list: FileSource[] }) {
  return (
    <span className="nt-item-src">
      {uniqueSources(list).map((s, i) => (
        <Link key={i} to={`/files/${s.file_id}`} title={s.filename}>
          {sourceText(s)}
        </Link>
      ))}
    </span>
  )
}

type Chat = { blockId: string; selection: string; turns: ChatTurn[]; proposal: string | null; applied: boolean }

function ChatPanel({
  chat,
  block,
  onChange,
  invalidate,
}: {
  chat: Chat
  block: NoteBlock | undefined
  onChange: (c: Chat) => void
  invalidate: () => void
}) {
  const [msg, setMsg] = useState('')
  const ask = useMutation({
    mutationFn: (message: string) => chatBlock(chat.blockId, { selection: chat.selection, message, history: chat.turns }),
    onSuccess: (res, message) => {
      onChange({
        ...chat,
        turns: [...chat.turns, { role: 'user', text: message }, { role: 'ai', text: res.reply }],
        proposal: res.proposal,
        applied: false,
      })
      setMsg('')
    },
  })
  const apply = useMutation({
    mutationFn: (text: string) => editBlock(chat.blockId, text, 'chat'),
    onSuccess: () => {
      onChange({ ...chat, proposal: null, applied: true })
      invalidate()
    },
  })
  if (!block) return <p className="muted">문단이 지워졌습니다.</p>
  const send = () => {
    if (msg.trim() && !ask.isPending) ask.mutate(msg.trim())
  }
  return (
    <div className="nt-chat">
      <p className="nt-chat-target">
        {chat.selection ? (
          <>
            고른 부분: <mark>{chat.selection.length > 120 ? `${chat.selection.slice(0, 120)}…` : chat.selection}</mark>
          </>
        ) : (
          <>문단 전체: {block.text.length > 100 ? `${block.text.slice(0, 100)}…` : block.text}</>
        )}
      </p>
      {chat.turns.length === 0 && (
        <p className="muted nt-meta">
          예: &ldquo;예시 하나 넣어 줘&rdquo;, &ldquo;더 짧게&rdquo;, &ldquo;이 부분이 왜 그런지 설명해 줘&rdquo;. AI는 이 문단의
          출처 자료만 보고 답합니다. 고친 안은 &lsquo;문단에 반영&rsquo;을 눌러야 노트에 들어갑니다.
        </p>
      )}
      <div className="nt-chat-log" aria-live="polite">
        {chat.turns.map((t, i) => (
          <div key={i} className={t.role === 'user' ? 'nt-chat-me' : 'nt-chat-ai'}>
            {t.text}
          </div>
        ))}
        {ask.isPending && <div className="nt-chat-ai muted">답을 쓰는 중…</div>}
      </div>
      {chat.proposal && (
        <div className="nt-proposal">
          <div className="nt-proposal-head">고친 안</div>
          <p>{chat.proposal}</p>
          <div className="nt-actions">
            <button type="button" className="primary" disabled={apply.isPending} onClick={() => apply.mutate(chat.proposal ?? '')}>
              문단에 반영
            </button>
            <button type="button" onClick={() => onChange({ ...chat, proposal: null })}>
              그대로 두기
            </button>
          </div>
          {apply.error && <p className="status status-error">{apply.error.message}</p>}
        </div>
      )}
      {chat.applied && <p className="status status-ok">문단에 반영했습니다. 다시 정리해도 이 문단은 남습니다.</p>}
      <div className="nt-chat-input">
        <textarea
          value={msg}
          rows={2}
          placeholder="이 부분을 어떻게 고칠까요?"
          aria-label="AI에게 할 말"
          onChange={(e) => setMsg(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              send()
            }
          }}
        />
        <button type="button" className="primary" disabled={!msg.trim() || ask.isPending} onClick={send}>
          보내기
        </button>
      </div>
      {ask.error && <p className="status status-error">{ask.error.message}</p>}
    </div>
  )
}

function Panel({
  tab,
  setTab,
  block,
  sections,
  chat,
  setChat,
  canWrite,
  onSection,
  invalidate,
  only,
}: {
  only?: PanelTab[]
  tab: PanelTab
  setTab: (t: PanelTab) => void
  block: NoteBlock | undefined
  sections: NoteSection[]
  chat: Chat | null
  setChat: (c: Chat | null) => void
  canWrite: boolean
  onSection: (id: string) => void
  invalidate: () => void
}) {
  const terms = sections.flatMap((s) => s.terms.slice(0, MAX_ITEMS).map((t) => ({ ...t, sec: s })))
  const formulas = sections.flatMap((s) => s.formulas.slice(0, MAX_ITEMS).map((f) => ({ ...f, sec: s })))
  const tabs = (
    [
      ['sources', '출처'],
      ['chat', 'AI와 고치기'],
      ['terms', `단어장 ${terms.length}`],
      ['more', '더 보기'],
    ] as [PanelTab, string][]
  ).filter(([k]) => !only || only.includes(k))
  const [big, setBig] = useState<number | null>(null)
  const bigTerm = big === null ? undefined : terms[big]
  return (
    <aside className="nt-panel" aria-label="노트 옆 칸">
      <div className="nt-panel-tabs" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? 'active' : ''} onClick={() => setTab(k)}>
            {label}
          </button>
        ))}
      </div>
      <div className="nt-panel-body">
        {tab === 'sources' &&
          (block ? (
            uniqueSources(block.sources).length > 0 ? (
              <ul className="nt-src-list">
                {uniqueSources(block.sources).map((s, i) => (
                  <SourceRow key={i} s={s} />
                ))}
              </ul>
            ) : (
              <p className="muted">이 문단은 출처가 없습니다{block.origin === 'user' ? '(내가 쓴 문단)' : ''}.</p>
            )
          ) : (
            <p className="muted">문단을 누르면 그 문단이 어느 자료(몇 주, 몇 쪽, 녹음 몇 분)에서 왔는지 여기 보입니다.</p>
          ))}
        {tab === 'chat' &&
          (!canWrite ? (
            <p className="muted">AI가 꺼져 있어 대화할 수 없습니다.</p>
          ) : chat ? (
            <ChatPanel chat={chat} block={block?.id === chat.blockId ? block : undefined} onChange={setChat} invalidate={invalidate} />
          ) : (
            <p className="muted">문단에서 글을 끌어 고르거나 문단 아래 &lsquo;AI와 고치기&rsquo;를 누르면, 그 부분을 두고 AI와 이야기하며 고칠 수 있습니다.</p>
          ))}
        {tab === 'terms' &&
          (terms.length === 0 ? (
            <p className="muted">지금 보이는 단원에서 뽑은 용어가 없습니다.</p>
          ) : (
            <dl className="nt-terms">
              {terms.map((t, i) => (
                <div key={i} className="nt-term">
                  <dt>
                    {t.name}
                    <button type="button" className="link-button nt-term-big-open" onClick={() => setBig(i)}>
                      크게 보기
                    </button>
                  </dt>
                  <dd>
                    {t.text}
                    <span className="nt-item-meta">
                      <button type="button" className="link-button" onClick={() => onSection(t.sec.id)}>
                        {t.sec.title}
                      </button>
                      <ItemSources list={t.sources} />
                    </span>
                  </dd>
                </div>
              ))}
            </dl>
          ))}
        {tab === 'more' &&
          (formulas.length === 0 ? (
            <p className="muted">더 볼 것이 없습니다. 자료에 수식이 나오면 여기에 수식 모음이 생깁니다.</p>
          ) : (
            <ul className="nt-formulas" aria-label={`수식 ${formulas.length}`}>
              <li className="nt-more-head">수식 {formulas.length}</li>
              {formulas.map((f, i) => (
                <li key={i}>
                  <div className="nt-formula-name">{f.name}</div>
                  <code className="nt-formula">{f.expr}</code>
                  {f.text && <div>{f.text}</div>}
                  <span className="nt-item-meta">
                    <button type="button" className="link-button" onClick={() => onSection(f.sec.id)}>
                      {f.sec.title}
                    </button>
                    <ItemSources list={f.sources} />
                  </span>
                </li>
              ))}
            </ul>
          ))}
      </div>
      {bigTerm && <TermBig term={bigTerm} onClose={() => setBig(null)} onSection={(id) => { setBig(null); onSection(id) }} />}
    </aside>
  )
}

function TermBig({
  term,
  onClose,
  onSection,
}: {
  term: NoteTerm & { sec: NoteSection }
  onClose: () => void
  onSection: (id: string) => void
}) {
  const ref = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    ref.current?.focus()
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])
  // 오른쪽 패널(sticky·overflow) 안에 그리면 창이 패널 크기로 잘린다(12/6 화면 확인). 문서 맨 위에 그린다
  return createPortal(
    <div className="nt-big-backdrop" onClick={onClose}>
      <div className="nt-big" role="dialog" aria-modal="true" aria-label={`단어 ${term.name}`} onClick={(e) => e.stopPropagation()}>
        <div className="nt-big-name">{term.name}</div>
        <p className="nt-big-text">{term.text}</p>
        <div className="nt-item-meta">
          <button type="button" className="link-button" onClick={() => onSection(term.sec.id)}>
            &lsquo;{term.sec.title}&rsquo; 단원으로
          </button>
          <ItemSources list={term.sources} />
        </div>
        <button ref={ref} type="button" className="nt-big-close" onClick={onClose}>
          닫기
        </button>
      </div>
    </div>,
    document.body,
  )
}

function Status({ note, files }: { note: CourseNote; files: number }) {
  if (note.status === 'writing') {
    const total = Math.max(note.steps_total, 1)
    const at = Math.min(note.steps_done + 1, total)
    const what =
      note.mode === 'add' ? '새 자료를 들어갈 단원에 더하는 중' : note.written_at ? '노트를 전체 다시 정리하는 중' : `자료 ${files}개를 읽어 노트를 처음 정리하는 중`
    return (
      <span className="nt-status nt-status-busy" role="status">
        {what}
        {total > 1 ? ` (${at}/${total})` : ''}
      </span>
    )
  }
  const lc = note.last_change
  if (!lc || !note.written_at) return null
  const where = lc.sections.length > 0 ? `'${lc.sections.join("', '")}'` : '노트'
  const added =
    lc.mode !== 'add'
      ? '전체 정리'
      : lc.file_count > 0
        ? `'${lc.files[0] ?? '새 자료'}'${lc.file_count > 1 ? ` 외 ${lc.file_count - 1}개` : ''}를 ${where}에 더함${
            lc.gone_count ? `, 지운 자료 ${lc.gone_count}개 뺌` : ''
          }`
        : `지운 자료 ${lc.gone_count ?? 0}개를 ${where}에서 뺌`
  return (
    <span className="nt-status muted">
      {when(lc.at)} {added}
    </span>
  )
}

export default function CourseNotes({ courseId, embed }: { courseId: string; embed?: NotesEmbed }) {
  const queryClient = useQueryClient()
  const q = useQuery({
    queryKey: ['course-notes', courseId],
    queryFn: () => getNotes(courseId),
  })
  const note = q.data?.note
  const [view, setView] = useState<View>('all')
  const [week, setWeek] = useState<number | null>(null) // 12/7: null이면 범위 전체
  const [editRange, setEditRange] = useState(false)
  const [target, setTarget] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [tab, setTab] = useState<PanelTab>('sources')
  const [chat, setChat] = useState<Chat | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const narrowScreen = useNarrow(960)
  const narrow = embed ? true : narrowScreen
  const earlier = useQuery({
    queryKey: ['course-notes', courseId, 'earlier', note?.written_at],
    queryFn: () => getEarlier(courseId),
    enabled: !!note && note.sections.length > 0,
    retry: false,
    staleTime: 60_000,
  })
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['course-notes', courseId] })
  const run = (force = false) => {
    setRunError(null)
    runAuto(queryClient, courseId, { force }).catch((e: Error) => setRunError(e.message))
  }
  const rewrite = useMutation({
    mutationFn: () =>
      writeNote(courseId, (n) =>
        queryClient.setQueryData(['course-notes', courseId], (old: typeof q.data) => (old ? { ...old, note: n } : old)),
      ),
    onSettled: invalidate,
  })

  // 버튼 없이 정리: 열었을 때 할 일이 있으면 시작한다(같은 탭에서 이미 돌고 있으면 그 진행을 같이 본다)
  const autoKey = note && q.data?.can_write && note.auto ? `${note.auto}|${note.stale}|${note.files}` : null
  const started = useRef<string | null>(null)
  useEffect(() => {
    if (!autoKey || started.current === autoKey || isRunning(courseId)) return
    started.current = autoKey
    run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoKey, courseId])

  useEffect(() => {
    if (!target) return
    document.getElementById(`note-sec-${target}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [target, view, week])

  const embedRange = embed?.range ?? null
  const embedWeek = embed?.week ?? null
  const rangeSections = useMemo(() => {
    if (!note) return []
    const range = embed ? (embedRange ?? undefined) : view === 'all' ? undefined : note.ranges?.[view]
    return range ? note.sections.flatMap((s) => rangeSection(s, range) ?? []) : note.sections
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [note, view, embedRange?.[0], embedRange?.[1], !!embed])

  // 고를 수 있는 주차: 범위를 골랐으면 그 범위, 전체면 노트에 나오는 첫 주~끝 주. 주차마다 문단 수
  const weeks = useMemo(() => {
    if (!note) return []
    const range = view === 'all' ? undefined : note.ranges?.[view]
    let lo = range?.[0]
    let hi = range?.[1]
    if (!range) {
      const all = rangeSections.flatMap((s) => [
        ...(s.week_from !== null ? [s.week_from, s.week_to ?? s.week_from] : []),
        ...s.blocks.flatMap((b) => sourceWeeks(b.sources)),
      ])
      if (all.length === 0) return []
      lo = Math.min(...all)
      hi = Math.max(...all)
    }
    if (lo === undefined || hi === undefined) return []
    const out: { week: number; blocks: number }[] = []
    for (let w = lo; w <= hi; w++) {
      out.push({ week: w, blocks: rangeSections.reduce((n, s) => n + (weekSection(s, w)?.blocks.length ?? 0), 0) })
    }
    return out
  }, [note, view, rangeSections])

  const shownWeek = embed ? embedWeek : week
  const shownSections = useMemo(
    () => (shownWeek === null ? rangeSections : rangeSections.flatMap((s) => weekSection(s, shownWeek) ?? [])),
    [rangeSections, shownWeek],
  )

  if (q.isPending) return <p className="placeholder">통합 노트를 불러오는 중…</p>
  if (q.error || !q.data || !note) return <p className="status status-error">통합 노트를 불러오지 못했습니다. {q.error?.message}</p>
  const canWrite = q.data.can_write
  const writing = note.status === 'writing'
  const blocks = note.sections.flatMap((s) => s.blocks)
  const selBlock = blocks.find((b) => b.id === selected)
  const onAsk = (block: NoteBlock, selection: string) => {
    setSelected(block.id)
    setChat((c) => (c && c.blockId === block.id && c.selection === selection ? c : { blockId: block.id, selection, turns: [], proposal: null, applied: false }))
    setTab('chat')
  }
  const goSection = (id: string) => {
    if (!shownSections.some((s) => s.id === id)) {
      setWeek(null)
      if (!rangeSections.some((s) => s.id === id)) setView('all')
    }
    setTarget(id)
  }
  const panel = (
    <Panel
      tab={tab}
      setTab={setTab}
      block={selBlock}
      sections={shownSections}
      chat={chat}
      setChat={setChat}
      canWrite={canWrite}
      onSection={goSection}
      invalidate={invalidate}
      only={embed ? ['sources', 'chat'] : undefined}
    />
  )
  const ranges = note.ranges

  return (
    <section className="nt" aria-label="통합 노트">
      <div className="nt-bar">
        {ranges && !embed && (
          <div className="nt-scopes" role="tablist" aria-label="시험 범위">
            {(['all', 'midterm', 'final'] as View[]).map((k) => {
              const r = k === 'all' ? undefined : ranges[k]
              if (k !== 'all' && !r) return null
              return (
                <button
                  key={k}
                  type="button"
                  role="tab"
                  aria-selected={view === k}
                  className={view === k ? 'active' : ''}
                  onClick={() => {
                    setView(k)
                    setWeek(null)
                    setTarget(null)
                  }}
                >
                  {k === 'all' ? '전체' : RANGE_LABEL[k]}
                  {r && <span className="nt-scope-weeks"> · {weeksText(r[0], r[1])}</span>}
                </button>
              )
            })}
          </div>
        )}
        {ranges &&
          !embed &&
          (editRange ? (
            <RangeEditor courseId={courseId} note={note} onDone={() => setEditRange(false)} />
          ) : (
            <button type="button" className="link-button" onClick={() => setEditRange(true)}>
              범위 고치기
            </button>
          ))}
        <span className="nt-spacer" />
        <Status note={note} files={note.files} />
        {canWrite && note.past && note.stale > 0 && !writing && (
          <button type="button" onClick={() => run(true)}>
            새 자료 {note.stale}개 더하기
          </button>
        )}
        {note.sections.length > 0 && !adding && (
          <button type="button" className="link-button" onClick={() => setAdding(true)}>
            문단 더하기
          </button>
        )}
        {canWrite && note.written_at && !writing && (
          <button
            type="button"
            className="link-button"
            disabled={rewrite.isPending}
            onClick={() => {
              if (window.confirm('노트 전체를 처음부터 다시 정리할까요? 내가 고친 문단과 붙여 넣은 문단은 남습니다. 자료가 많으면 1분 넘게 걸립니다.'))
                rewrite.mutate()
            }}
          >
            전체 다시 정리
          </button>
        )}
      </div>
      {!embed && weeks.length > 1 && note.sections.length > 0 && (
        <div className="nt-weeks" role="tablist" aria-label="주차">
          <button type="button" role="tab" aria-selected={week === null} className={week === null ? 'active' : ''} onClick={() => setWeek(null)}>
            {view === 'all' ? '모든 주차' : `${RANGE_LABEL[view]} 전체`}
          </button>
          {weeks.map((w) => (
            <button
              key={w.week}
              type="button"
              role="tab"
              aria-selected={week === w.week}
              className={week === w.week ? 'active' : ''}
              disabled={w.blocks === 0}
              title={w.blocks === 0 ? `${w.week}주 자료에서 나온 문단이 없습니다` : `${w.week}주 자료에서 나온 문단 ${w.blocks}개`}
              onClick={() => {
                setWeek(w.week)
                setTarget(null)
              }}
            >
              {w.week}주
            </button>
          ))}
        </div>
      )}

      {adding && note.sections.length > 0 && (
        <AddBlock
          sections={note.sections}
          initial={note.sections.find((s) => s.blocks.some((b) => b.id === selected))?.id ?? shownSections[0]?.id}
          onClose={() => setAdding(false)}
          invalidate={invalidate}
        />
      )}
      {(runError || rewrite.error) && <p className="status status-error">{runError ?? rewrite.error?.message}</p>}
      {!writing && note.status === 'failed' && note.error && (
        <p className="status status-error">
          지난번 정리가 끝나지 않았습니다. {note.error}{' '}
          {canWrite && (
            <button type="button" className="link-button" onClick={() => run(true)}>
              다시 시도
            </button>
          )}
        </p>
      )}
      {!canWrite && <p className="notice">AI가 꺼져 있어 노트를 정리할 수 없습니다. 이미 쓴 노트는 읽고 고칠 수 있습니다.</p>}
      {note.past && !note.written_at && canWrite && note.files > 0 && !writing && (
        <p className="notice">
          지난 학기 과목이라 자동으로 정리하지 않습니다.{' '}
          <button type="button" className="link-button" onClick={() => run(true)}>
            자료 {note.files}개로 노트 만들기
          </button>
        </p>
      )}

      {embed && shownSections.length === 0 && !writing ? (
        embed.empty
      ) : embed ? (
        <div className="nt-sections nt-embed">
          {shownSections.length === 0 && <p className="muted">자료를 읽어 노트를 정리하고 있습니다. 다른 화면으로 가도 계속 정리합니다.</p>}
          {shownSections.map((s) => (
            <section key={s.id} id={`note-sec-${s.id}`} className={`nt-section${target === s.id ? ' nt-target' : ''}`}>
              <h3>
                {s.week_from !== null && <span className="nt-wk">{weeksText(s.week_from, s.week_to)}차</span>}
                {s.title}
              </h3>
              <Earlier items={earlier.data?.[s.id]} />
              {s.blocks.map((b) => (
                <div key={`${b.id}-${b.text.length}`}>
                  <Block
                    block={b}
                    selected={selected === b.id}
                    onSelect={() => setSelected(selected === b.id ? null : b.id)}
                    onAsk={(sel) => onAsk(b, sel)}
                    onRef={goSection}
                    invalidate={invalidate}
                  />
                  {selected === b.id && <div className="nt-inline-panel">{panel}</div>}
                </div>
              ))}
            </section>
          ))}
          {shownSections.length > 0 && embed.outside && <p className="muted nt-meta nt-outside">{embed.outside}</p>}
        </div>
      ) : note.sections.length === 0 ? (
        <div className="nt-empty">
          {note.files === 0 ? (
            <p>
              글이 있는 자료가 아직 없습니다. eClass 강의 자료를 받으면(과목을 열 때 저절로 받습니다) 버튼을 누르지 않아도 단원별
              노트로 정리됩니다. 내 필기나 녹음을 더하면 함께 정리합니다.
            </p>
          ) : writing ? (
            <p>
              자료 {note.files}개(강의 자료, 필기, 녹음 출제 암시)를 읽어 단원별로 정리하고 있습니다. 문단마다 어느 자료에서
              왔는지 붙입니다. 자료 양에 따라 1분 넘게 걸릴 수 있고, 다른 화면으로 가도 계속 정리합니다.
            </p>
          ) : note.written_at ? (
            <p>노트에 넣을 내용을 찾지 못했습니다. 자료를 더 올리면 다시 정리합니다.</p>
          ) : (
            <p>곧 자료 {note.files}개로 노트를 정리합니다.</p>
          )}
        </div>
      ) : (
        <div className="nt-body">
          <nav className="nt-toc" aria-label="단원">
            <div className="nt-toc-head">
              {week !== null && `${week}주 · `}단원 {shownSections.length}
              {(view !== 'all' || week !== null) && <span className="muted"> / 전체 {note.sections.length}</span>}
            </div>
            {shownSections.map((s) => (
              <a
                key={s.id}
                href={`#note-sec-${s.id}`}
                onClick={(e) => {
                  e.preventDefault()
                  setTarget(s.id)
                }}
              >
                {s.title}
              </a>
            ))}
            <div className="nt-legend">
              <span className="nt-legend-rec">녹음에서 강조</span>
              <span className="nt-legend-emph">필기에서 강조</span>
              <span className="nt-legend-note">필기로 더해짐</span>
            </div>
          </nav>
          <div className="nt-sections">
            {shownSections.length === 0 &&
              (week !== null ? (
                <p className="muted">{week}주 자료에서 나온 문단이 없습니다.</p>
              ) : (
                <p className="muted">이 범위({view !== 'all' && ranges?.[view] ? weeksText(ranges[view]![0], ranges[view]![1]) : ''})에 든 단원이 없습니다.</p>
              ))}
            {week !== null && shownSections.length > 0 && (
              <p className="muted nt-week-note">{week}주 자료에서 나온 문단만 보입니다. 단원 전체는 위에서 &lsquo;{view === 'all' ? '모든 주차' : `${RANGE_LABEL[view]} 전체`}&rsquo;를 누르면 보입니다.</p>
            )}
            {shownSections.map((s) => (
              <section key={s.id} id={`note-sec-${s.id}`} className={`nt-section${target === s.id ? ' nt-target' : ''}`}>
                <h3>
                  {s.title}{' '}
                  {s.week_from !== null && <span className="muted nt-sec-weeks">{weeksText(s.week_from, s.week_to)}</span>}
                </h3>
                <Earlier items={earlier.data?.[s.id]} />
                {s.blocks.map((b) => (
                  <div key={`${b.id}-${b.text.length}`}>
                    <Block
                      block={b}
                      selected={selected === b.id}
                      onSelect={() => setSelected(b.id)}
                      onAsk={(sel) => onAsk(b, sel)}
                      onRef={goSection}
                      invalidate={invalidate}
                    />
                    {narrow && selected === b.id && <div className="nt-inline-panel">{panel}</div>}
                  </div>
                ))}
              </section>
            ))}
            <p className="muted nt-meta">
              AI가 과목 자료를 단원별로 묶어 쓴 노트라 빠지거나 틀린 곳이 있을 수 있습니다. 문단을 누르면 출처가 보이고, 출처를
              누르면 원래 자료가 열립니다. 문단 {week === null ? blocks.length : `${shownSections.reduce((n, s) => n + s.blocks.length, 0)}개 / 전체 ${blocks.length}`}개.
            </p>
          </div>
          {!narrow && panel}
        </div>
      )}
    </section>
  )
}
