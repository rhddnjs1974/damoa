// 과목 통합 노트(12/4 김범수 교수님 면담 '단권화', 최재원 선택 docs/meeting-2026-12-04.md 8절)
// 과목 첫 화면. 시험 범위(중간까지, 기말까지)마다 노트 하나. 단원 > 문단, 문단마다 출처와 표시(녹음에서 강조, 필기로 더해짐)
// AI가 쓴 문단은 고칠 수 있고, 바깥 AI 답을 붙여 넣거나 직접 쓸 수 있다. 다시 쓰기는 고친·붙여 넣은 문단을 남긴다
// 12/5 박해용 의견 반영: '필기에서 강조' 표시, 같은 노트 안 앞 단원 참고, 단원 옆에 지난 학기 다른 과목의 비슷한 자료
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { recordRelatedOpen } from '../api/enrich.ts'
import {
  addBlock,
  deleteBlock,
  editBlock,
  getEarlier,
  getNotes,
  setNoteRange,
  writeNote,
  type CourseNote,
  type EarlierMaterial,
  type NoteBlock,
  type NoteScope,
  type NoteSection,
  type NoteSource,
} from '../api/notes.ts'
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
  if (s.page !== undefined) parts.push(`${s.page}쪽`)
  if (s.time) parts.push(s.time)
  if (s.kind === 'recording' && s.importance) parts.push(`출제 암시 ${IMPORTANCE[s.importance]}`)
  if (s.emphasis) parts.push('강조 표시')
  return parts.join(' ')
}

function Sources({ block }: { block: NoteBlock }) {
  // 같은 파일·쪽·시각은 한 번만
  const seen = new Set<string>()
  const list = block.sources.filter((s) => {
    const key = s.kind === 'external_ai' ? 'ext' : `${s.file_id}|${s.page ?? ''}|${s.time ?? ''}|${s.kind}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
  if (list.length === 0 && block.origin === 'ai') return null
  return (
    <div className="nt-sources">
      {list.map((s, i) =>
        s.kind === 'external_ai' ? (
          <span key={i} className="nt-chip">
            {sourceText(s)}
          </span>
        ) : (
          <Link key={i} className="nt-chip" to={`/files/${s.file_id}`} title={s.filename}>
            {sourceText(s)}
            <span className="nt-chip-file"> · {s.filename}</span>
          </Link>
        ),
      )}
      {block.edited && <span className="nt-chip nt-chip-mine">내가 고침</span>}
      {block.origin === 'user' && <span className="nt-chip nt-chip-mine">내가 씀</span>}
    </div>
  )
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
  scope,
  onRef,
  invalidate,
}: {
  block: NoteBlock
  scope: NoteScope
  onRef: (sectionId: string, scope: NoteScope) => void
  invalidate: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(block.text)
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
  const rec = block.badges.some((b) => b.kind === 'recording')
  const emph = block.badges.some((b) => b.kind === 'note_emphasis')
  const noteOnly = block.badges.some((b) => b.kind === 'note_only')
  const cls = `nt-block${rec ? ' nt-rec' : emph ? ' nt-emph' : noteOnly ? ' nt-note' : ''}${block.origin !== 'ai' ? ' nt-mine' : ''}`
  return (
    <div className={cls}>
      <Badges block={block} />
      {editing ? (
        <div className="nt-edit">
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
        <p className="nt-text">{block.text}</p>
      )}
      {block.refs.length > 0 && (
        <div className="nt-sources">
          {block.refs.map((r) =>
            r.scope === scope ? (
              <button key={r.section_id} type="button" className="nt-chip nt-chip-ref" onClick={() => onRef(r.section_id, scope)}>
                앞 단원 &apos;{r.title}&apos; 참고
              </button>
            ) : (
              <button key={r.section_id} type="button" className="nt-chip nt-chip-ref" onClick={() => onRef(r.section_id, 'midterm')}>
                중간 노트 {weeksText(r.week_from, r.week_to)} &apos;{r.title}
                &apos; 참고
              </button>
            ),
          )}
        </div>
      )}
      <Sources block={block} />
      {!editing && (
        <div className="nt-actions nt-block-actions">
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setDraft(block.text)
              setEditing(true)
            }}
          >
            고치기
          </button>
          <button
            type="button"
            className="link-button"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm('이 문단을 지울까요? AI가 쓴 문단은 다시 쓰기를 하면 새로 생길 수 있습니다.')) remove.mutate()
            }}
          >
            지우기
          </button>
        </div>
      )}
    </div>
  )
}

function AddBlock({ section, invalidate }: { section: NoteSection; invalidate: () => void }) {
  const [origin, setOrigin] = useState<'pasted' | 'user' | null>(null)
  const [text, setText] = useState('')
  const add = useMutation({
    mutationFn: () => addBlock(section.id, text, origin ?? 'pasted'),
    onSuccess: () => {
      setOrigin(null)
      setText('')
      invalidate()
    },
  })
  if (origin === null) {
    return (
      <div className="nt-actions nt-add">
        <button type="button" onClick={() => setOrigin('pasted')}>
          AI 답 붙여넣기
        </button>
        <button type="button" onClick={() => setOrigin('user')}>
          직접 쓰기
        </button>
      </div>
    )
  }
  return (
    <div className="nt-edit nt-add">
      <p className="muted">
        {origin === 'pasted'
          ? `ChatGPT·Claude 같은 바깥 AI에서 받은 답을 붙여 넣으면 '${section.title}' 단원 끝에 '외부 AI 답'으로 들어갑니다. 글과 목록까지 받습니다.`
          : `'${section.title}' 단원 끝에 내가 쓴 문단으로 들어갑니다.`}
      </p>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={5}
        aria-label={origin === 'pasted' ? 'AI 답 붙여넣기' : '직접 쓰기'}
      />
      <div className="nt-actions">
        <button type="button" className="primary" disabled={add.isPending || !text.trim()} onClick={() => add.mutate()}>
          넣기
        </button>
        <button
          type="button"
          onClick={() => {
            setOrigin(null)
            setText('')
          }}
        >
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
  const [from, setFrom] = useState(String(note.week_from ?? 1))
  const [to, setTo] = useState(String(note.week_to ?? 1))
  const save = useMutation({
    mutationFn: () => setNoteRange(courseId, note.scope, Number(from), Number(to)),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ['course-notes', courseId],
      })
      onDone()
    },
  })
  const bad = !(Number(from) >= 1 && Number(to) >= Number(from) && Number(to) <= 30)
  return (
    <span className="nt-range-edit">
      <label>
        <input type="number" min={1} max={30} value={from} onChange={(e) => setFrom(e.target.value)} aria-label="시작 주차" />
        주부터
      </label>
      <label>
        <input type="number" min={1} max={30} value={to} onChange={(e) => setTo(e.target.value)} aria-label="끝 주차" />
        주까지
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

// 처음 고르는 범위: 가장 최근에 쓴 노트, 없으면 첫 범위
function pickCurrent(notes: CourseNote[], scope: NoteScope | null): CourseNote | undefined {
  const latest = [...notes].filter((n) => n.written_at).sort((a, b) => (b.written_at ?? '').localeCompare(a.written_at ?? ''))[0]
  return notes.find((n) => n.scope === scope) ?? latest ?? notes[0]
}

export default function CourseNotes({ courseId }: { courseId: string }) {
  const queryClient = useQueryClient()
  const q = useQuery({
    queryKey: ['course-notes', courseId],
    queryFn: () => getNotes(courseId),
  })
  const [scope, setScope] = useState<NoteScope | null>(null)
  const [editRange, setEditRange] = useState(false)
  const [progress, setProgress] = useState<CourseNote | null>(null)
  const [target, setTarget] = useState<string | null>(null)
  const picked = q.data ? pickCurrent(q.data.notes, scope) : undefined
  const earlier = useQuery({
    queryKey: ['course-notes', courseId, 'earlier', picked?.scope, picked?.written_at],
    queryFn: () => getEarlier(courseId, picked?.scope ?? 'midterm'),
    enabled: !!picked && picked.sections.length > 0,
    retry: false,
    staleTime: 60_000,
  })
  const invalidate = () =>
    void queryClient.invalidateQueries({
      queryKey: ['course-notes', courseId],
    })
  const write = useMutation({
    mutationFn: (s: NoteScope) => writeNote(courseId, s, setProgress),
    onSettled: () => {
      setProgress(null)
      invalidate()
    },
  })

  useEffect(() => {
    if (!target) return
    document.getElementById(`note-sec-${target}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [target, scope, q.data])

  if (q.isPending) return <p className="placeholder">통합 노트를 불러오는 중…</p>
  if (q.error || !q.data) return <p className="status status-error">통합 노트를 불러오지 못했습니다. {q.error?.message}</p>
  const notes = q.data.notes
  const current = pickCurrent(notes, scope)
  if (!current) return null
  const busy = write.isPending
  const shown = busy && progress?.scope === current.scope ? progress : current
  const onRef = (sectionId: string, to: NoteScope) => {
    if (notes.some((n) => n.scope === to)) setScope(to)
    setTarget(sectionId)
  }
  const blocks = current.sections.reduce((n, s) => n + s.blocks.length, 0)

  return (
    <section className="nt" aria-label="통합 노트">
      <div className="nt-bar">
        {notes.length > 1 && (
          <div className="nt-scopes" role="tablist" aria-label="시험 범위">
            {notes.map((n) => (
              <button
                key={n.scope}
                type="button"
                role="tab"
                aria-selected={n.scope === current.scope}
                className={n.scope === current.scope ? 'active' : ''}
                onClick={() => {
                  setScope(n.scope)
                  setEditRange(false)
                  setTarget(null)
                }}
              >
                {n.label}
                {n.week_from !== null && <span className="nt-scope-weeks"> · {weeksText(n.week_from, n.week_to)}</span>}
              </button>
            ))}
          </div>
        )}
        {current.week_from !== null &&
          (editRange ? (
            <RangeEditor courseId={courseId} note={current} onDone={() => setEditRange(false)} />
          ) : (
            <button type="button" className="link-button" disabled={busy} onClick={() => setEditRange(true)}>
              범위 고치기
            </button>
          ))}
        <span className="nt-spacer" />
        {current.written_at && (
          <span className="muted nt-meta">
            {when(current.written_at)}에 씀{current.stale > 0 ? ` · 그 뒤 새 자료 ${current.stale}개` : ''}
          </span>
        )}
        {q.data.can_write && current.files_in_range > 0 && (
          <button
            type="button"
            className={current.written_at ? '' : 'primary'}
            disabled={busy}
            onClick={() => write.mutate(current.scope)}
          >
            {busy ? '쓰는 중…' : current.written_at ? '다시 쓰기' : '노트 쓰기'}
          </button>
        )}
      </div>

      {busy && shown.status === 'writing' && (
        <p className="notice">
          범위 안 자료를 읽어 노트를 쓰는 중입니다
          {shown.steps_total > 1 ? ` (묶음 ${Math.min(shown.steps_done + 1, shown.steps_total)}/${shown.steps_total})` : ''}. 자료
          양에 따라 1분 넘게 걸릴 수 있습니다.
        </p>
      )}
      {write.error && <p className="status status-error">{write.error.message}</p>}
      {!busy && current.status === 'failed' && current.error && (
        <p className="status status-error">지난번 쓰기가 끝나지 않았습니다. {current.error}</p>
      )}
      {!q.data.can_write && <p className="notice">AI가 꺼져 있어 노트를 쓸 수 없습니다. 이미 쓴 노트는 읽고 고칠 수 있습니다.</p>}
      {current.undated > 0 && (
        <p className="muted nt-meta">
          주차가 정해지지 않은 자료 {current.undated}개는 넣지 않았습니다. 자료 탭에서 주차를 정하면 들어갑니다.
        </p>
      )}

      {current.sections.length === 0 ? (
        <div className="nt-empty">
          {current.files_in_range === 0 ? (
            <p>
              이 범위({weeksText(current.week_from, current.week_to) || '전체'}
              )에 글이 있는 자료가 아직 없습니다. 자료 탭에서 강의안, 필기, 녹음 전사본을 올리면 노트를 쓸 수 있습니다.
            </p>
          ) : current.written_at ? (
            <p>노트에 넣을 내용을 찾지 못했습니다. 자료를 더 올린 뒤 다시 써 주세요.</p>
          ) : (
            <p>
              아직 이 범위의 통합 노트가 없습니다. &apos;노트 쓰기&apos;를 누르면 범위 안 자료 {current.files_in_range}개(강의
              자료, 필기, 녹음 출제 암시)를 읽어 단원별로 정리하고, 문단마다 어느 자료에서 왔는지 붙입니다.
            </p>
          )}
        </div>
      ) : (
        <div className="nt-body">
          <nav className="nt-toc" aria-label="단원">
            <div className="nt-toc-head">단원 {current.sections.length}</div>
            {current.sections.map((s) => (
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
            {current.sections.map((s) => (
              <section key={s.id} id={`note-sec-${s.id}`} className={`nt-section${target === s.id ? ' nt-target' : ''}`}>
                <h3>
                  {s.title}{' '}
                  {s.week_from !== null && <span className="muted nt-sec-weeks">{weeksText(s.week_from, s.week_to)}</span>}
                </h3>
                <Earlier items={earlier.data?.[s.id]} />
                {s.blocks.map((b) => (
                  <Block key={`${b.id}-${b.text.length}`} block={b} scope={current.scope} onRef={onRef} invalidate={invalidate} />
                ))}
                <AddBlock section={s} invalidate={invalidate} />
              </section>
            ))}
            <p className="muted nt-meta">
              AI가 범위 안 자료를 묶어 쓴 노트라 빠지거나 틀린 곳이 있을 수 있습니다. 문단 아래 출처를 누르면 원래 자료가
              열립니다.
              {blocks > 0 ? ` 문단 ${blocks}개.` : ''}
            </p>
          </div>
        </div>
      )}
    </section>
  )
}
