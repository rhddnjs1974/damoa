// 과목 화면 '시험 대비'와 '주차별 보기'(12/4 김민성 시안 '과목 화면 — 시험 대비 요약 노트', 12/7 최재원 '이대로 만들어').
// docs/course-exam-prep.md
// - 위: 시험 카드(시험 고르기, 시험 날짜와 eClass에서 찾은 근거, 주차 칩으로 시험 범위 고르기)
// - 왼쪽: 시험 대비 요약 노트. 통합 노트(12/5 자동 정리)를 시험 범위로 걸러 보인다. 보일 단원이 없으면 세 갈래로 시작한다
//   ① 사이트에서 요약 노트 만들기 ② 요약 추가(Notion·Google Docs·GoodNotes에서 만든 요약 올리기) ③ 범위 자료 내려받기
// - 오른쪽: 단어장·시험 범위, 수식 모음, 강의 자료, 내가 더한 칸, 칸 더 추가하기
// - '이전 과목과 연결 보기'를 켜면 노트·단어장의 낱말 가운데 다른 과목 자료에도 나오는 것에 표시가 붙고, 누르면 그곳을 띄운다
// 통합 노트는 학기 하나에 하나라 '이 범위로 만들기'도 학기 노트를 정리하고 여기서는 범위 안 단원만 보인다(화면에 그렇게 적는다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { setMaterialKind, type CourseDetail, type FileItem } from '../api/client.ts'
import {
  addCard,
  addExam,
  deleteCard,
  deleteExam,
  editCard,
  editExam,
  getCards,
  getExams,
  getLinks,
  getSummaries,
  importCard,
  type Card,
  type CardItem,
  type CardKind,
  type Exam,
  type ExamsState,
  type LinkMap,
  type TermLink,
} from '../api/examPrep.ts'
import { getNotes, type NoteSection } from '../api/notes.ts'
import { BundleStatus } from '../download/BulkDownload.tsx'
import { useBundle } from '../download/useBundle.ts'
import { courseFiles, makePlan } from '../download/plan.ts'
import { blocksToDocx } from '../export/docx.ts'
import { MIME, downloadData } from '../export/download.ts'
import { blocksToMarkdown } from '../export/markdown.ts'
import type { Block } from '../export/blocks.ts'
import { safeFileName } from '../export/names.ts'
import { useUpload } from '../upload/state.ts'
import { isRunning, runAuto } from './autoRunner.ts'
import CourseNotes from './CourseNotes.tsx'
import { LinkMarksContext } from './linkMarks.ts'
import { MAX_ITEMS, rangeSection, weekSection } from './noteView.ts'
import './examprep.css'

export type PrepMode = 'exam' | 'week'

const CARD_KIND: Record<CardKind, { label: string; pair: [string, string] | null }> = {
  vocab: { label: '단어장', pair: ['낱말', '뜻'] },
  formula: { label: '수식 모음', pair: ['이름', '식'] },
  flashcard: { label: '플래시카드', pair: ['앞', '뒤'] },
  quiz: { label: '문제·퀴즈', pair: ['문제', '답'] },
  link: { label: '링크·영상', pair: null },
  memo: { label: '메모', pair: null },
}
const ADD_KINDS: CardKind[] = ['formula', 'flashcard', 'quiz', 'vocab', 'link', 'memo']
const SOURCE_LABEL: Record<Card['source'], string> = { user: '여기서 만듦', quizlet: 'Quizlet에서 가져옴', anki: 'Anki에서 가져옴', csv: 'CSV에서 가져옴' }

function md(iso: string | null): string {
  if (!iso) return ''
  const [, m, d] = iso.split('-')
  return `${Number(m)}/${Number(d)}`
}

function weekday(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  return '일월화수목금토'[new Date(y, m - 1, d).getDay()]
}

function rangeText(a: number, b: number): string {
  return a === b ? `${a}주차` : `${a}~${b}주차`
}

const isLecture = (f: FileItem) => f.material_kind === 'LECTURE'

// 시험을 고르지 않았으면 다가오는 시험(날짜가 지나지 않았거나 범위 끝이 이번 주 이후), 없으면 마지막 시험
function defaultExam(exams: Exam[], currentWeek: number | null): Exam | undefined {
  const today = new Date().toISOString().slice(0, 10)
  const upcoming = exams.filter((e) => (e.exam_date ? e.exam_date >= today : currentWeek === null || e.week_to + 1 >= currentWeek))
  return upcoming.sort((a, b) => a.week_to - b.week_to)[0] ?? exams[exams.length - 1]
}

function sectionWords(sections: NoteSection[]): string[] {
  const out: string[] = []
  for (const s of sections) {
    for (const t of [...s.terms.slice(0, MAX_ITEMS), ...s.formulas.slice(0, MAX_ITEMS)]) {
      if (t.name && !out.includes(t.name)) out.push(t.name)
    }
  }
  return out
}

// --- 이전 과목 연결 띄우기 -------------------------------------------------------------------------------------------

type LinkPop = { word: string; at: DOMRect; links: TermLink[] }

function LinkPopover({ pop, onClose }: { pop: LinkPop; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    const out = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && onClose()
    window.addEventListener('keydown', esc)
    window.setTimeout(() => window.addEventListener('mousedown', out), 0)
    return () => {
      window.removeEventListener('keydown', esc)
      window.removeEventListener('mousedown', out)
    }
  }, [onClose])
  const width = 360
  const left = Math.max(8, Math.min(pop.at.left, window.innerWidth - width - 8))
  const below = pop.at.bottom + 8
  const top = below + 260 > window.innerHeight ? Math.max(8, pop.at.top - 268) : below
  return createPortal(
    <div ref={ref} className="ep-pop" role="dialog" aria-label={`${pop.word} 이전 과목 연결`} style={{ left, top, width }}>
      <div className="ep-pop-head">
        <strong>{pop.word}</strong>
        <span className="ep-pill ep-pill-warn">다른 과목 {pop.links.length}곳</span>
        <button type="button" className="link-button ep-pop-close" onClick={onClose} aria-label="닫기">
          닫기
        </button>
      </div>
      {pop.links.map((l) => (
        <Link key={l.file_id} to={`/files/${l.file_id}`} className="ep-pop-item" onClick={onClose}>
          <span className="ep-pop-course">
            {l.course_name} · {l.same_term ? '같은 학기' : (l.term_name ?? '학기 모름')}
          </span>
          <span className="muted ep-pop-file">
            {l.kind} · {l.filename}
          </span>
          <span className="ep-pop-snip">{l.snippet}</span>
        </Link>
      ))}
    </div>,
    document.body,
  )
}

// --- 시험 카드 --------------------------------------------------------------------------------------------------------

function ExamForm({
  init,
  maxWeek,
  onSave,
  onCancel,
  onDelete,
  busy,
  error,
}: {
  init: { name: string; week_from: number; week_to: number; exam_date: string | null }
  maxWeek: number
  onSave: (v: { name: string; week_from: number; week_to: number; exam_date: string | null }) => void
  onCancel: () => void
  onDelete?: () => void
  busy: boolean
  error: string | null
}) {
  const [v, setV] = useState({ name: init.name, from: String(init.week_from), to: String(init.week_to), date: init.exam_date ?? '' })
  const a = Number(v.from)
  const b = Number(v.to)
  const bad = !v.name.trim() || !(a >= 1 && b >= a && b <= 30)
  return (
    <div className="ep-exam-form">
      <label>
        이름 <input value={v.name} maxLength={40} onChange={(e) => setV({ ...v, name: e.target.value })} />
      </label>
      <label>
        범위 <input type="number" min={1} max={Math.max(maxWeek, 30)} value={v.from} onChange={(e) => setV({ ...v, from: e.target.value })} aria-label="범위 시작 주차" />
        ~
        <input type="number" min={1} max={Math.max(maxWeek, 30)} value={v.to} onChange={(e) => setV({ ...v, to: e.target.value })} aria-label="범위 끝 주차" />
        주차
      </label>
      <label>
        시험 날짜 <input type="date" value={v.date} onChange={(e) => setV({ ...v, date: e.target.value })} />
      </label>
      <span className="ep-actions">
        <button type="button" className="primary" disabled={bad || busy} onClick={() => onSave({ name: v.name, week_from: a, week_to: b, exam_date: v.date || null })}>
          저장
        </button>
        <button type="button" onClick={onCancel}>
          그만두기
        </button>
        {onDelete && (
          <button type="button" className="link-button ep-danger" onClick={onDelete} disabled={busy}>
            이 시험 지우기
          </button>
        )}
      </span>
      {bad && <span className="status status-error">이름을 적고, 시작 주차가 끝 주차보다 늦지 않게 해 주세요(1~30주).</span>}
      {error && <span className="status status-error">{error}</span>}
    </div>
  )
}

function ExamCard({
  course,
  state,
  exam,
  pickAll,
  onPick,
}: {
  course: CourseDetail
  state: ExamsState
  exam: Exam | undefined
  pickAll: boolean
  onPick: (id: string | 'all') => void
}) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<'edit' | 'add' | null>(null)
  const [start, setStart] = useState<number | null>(null) // 주차 칩: 처음 누른 주차(끝 주차를 기다림)
  const done = (s: ExamsState) => {
    queryClient.setQueryData(['exams', course.id], s)
    void queryClient.invalidateQueries({ queryKey: ['course-notes', course.id] })
  }
  const save = useMutation({
    mutationFn: (body: Parameters<typeof editExam>[1]) => editExam(exam!.id, body),
    onSuccess: (s) => {
      done(s)
      setEditing(null)
      setStart(null)
    },
  })
  const add = useMutation({
    mutationFn: (body: Parameters<typeof addExam>[1]) => addExam(course.id, body),
    onSuccess: (s) => {
      done(s)
      setEditing(null)
      const made = s.exams[s.exams.length - 1]
      if (made) onPick(made.id)
    },
  })
  const remove = useMutation({
    mutationFn: () => deleteExam(exam!.id),
    onSuccess: (s) => {
      done(s)
      setEditing(null)
      onPick(s.exams[0]?.id ?? 'all')
    },
  })
  const maxWeek = Math.max(course.weeks.length, exam?.week_to ?? 0, 16)
  const weeks = Array.from({ length: maxWeek }, (_, i) => i + 1)
  const weekOf = (n: number) => course.weeks.find((w) => w.week_no === n)
  const dated = exam ? state.hints.find((h) => h.kind === exam.kind && h.exam_date) : undefined
  const notice = exam ? state.hints.find((h) => h.kind === exam.kind && h.source === 'eclass_notice') : undefined
  const examWeek = exam?.exam_week ?? null
  const ew = examWeek !== null ? weekOf(examWeek) : undefined
  const err = (save.error ?? add.error ?? remove.error)?.message ?? null

  const clickWeek = (n: number) => {
    if (!exam || save.isPending) return
    if (start === null) {
      setStart(n)
      return
    }
    const [a, b] = start <= n ? [start, n] : [n, start]
    setStart(null)
    save.mutate({ week_from: a, week_to: b })
  }

  return (
    <section className="ep-card ep-exam" aria-label="시험">
      <div className="ep-exam-tabs" role="tablist" aria-label="시험 고르기">
        {state.exams.map((e) => (
          <button key={e.id} type="button" role="tab" aria-selected={!pickAll && exam?.id === e.id} className={!pickAll && exam?.id === e.id ? 'active' : ''} onClick={() => onPick(e.id)}>
            {e.name}
          </button>
        ))}
        <button type="button" role="tab" aria-selected={pickAll} className={pickAll ? 'active' : ''} onClick={() => onPick('all')}>
          학기 전체
        </button>
        <button type="button" className="link-button" onClick={() => setEditing(editing === 'add' ? null : 'add')}>
          + 시험 더하기
        </button>
      </div>
      {editing === 'add' && (
        <ExamForm
          init={{ name: '', week_from: Math.max(1, (exam?.week_to ?? 8) - 2), week_to: exam?.week_to ?? 8, exam_date: null }}
          maxWeek={maxWeek}
          busy={add.isPending}
          error={add.error?.message ?? null}
          onCancel={() => setEditing(null)}
          onSave={(v) => add.mutate({ ...v, kind: 'other' })}
        />
      )}
      {pickAll || !exam ? (
        <p className="muted ep-exam-line">학기 노트 전체를 보입니다. 시험을 고르면 그 범위 단원만 보입니다.</p>
      ) : (
        <>
          <div className="ep-exam-line">
            <span className="ep-pill ep-pill-exam">{exam.name}</span>
            {exam.exam_date ? (
              <strong>
                {examWeek !== null ? `${examWeek}주차 · ` : ''}
                {md(exam.exam_date)}({weekday(exam.exam_date)})
                {ew?.start_date && ew.end_date && <span className="muted"> · 그 주 {md(ew.start_date)}–{md(ew.end_date)}</span>}
              </strong>
            ) : (
              <span className="muted">시험 날짜를 아직 모릅니다</span>
            )}
            {dated && dated.exam_date !== exam.exam_date && (
              <button type="button" className="ep-mini" disabled={save.isPending} onClick={() => save.mutate({ exam_date: dated.exam_date })}>
                {dated.source === 'calendar' ? '달력' : 'eClass 일정'}의 날짜({md(dated.exam_date)}) 넣기
              </button>
            )}
            {notice && (
              <span className="muted ep-notice">
                eClass 공지{' '}
                {notice.url ? (
                  <a href={notice.url} target="_blank" rel="noreferrer">
                    &ldquo;{notice.title}&rdquo;
                  </a>
                ) : (
                  <>&ldquo;{notice.title}&rdquo;</>
                )}
              </span>
            )}
            <span className="ep-spacer" />
            <button type="button" className="link-button" onClick={() => setEditing(editing === 'edit' ? null : 'edit')}>
              이름·날짜 고치기
            </button>
          </div>
          {editing === 'edit' && (
            <ExamForm
              init={exam}
              maxWeek={maxWeek}
              busy={save.isPending || remove.isPending}
              error={err}
              onCancel={() => setEditing(null)}
              onSave={(v) => save.mutate(v)}
              onDelete={() => {
                if (window.confirm(`'${exam.name}'을(를) 지울까요? 노트와 자료는 그대로 남습니다.`)) remove.mutate()
              }}
            />
          )}
          <div className="ep-range">
            <span className="ep-range-label">시험 범위</span>
            <span className="ep-range-value">
              {rangeText(exam.week_from, exam.week_to)}
              {exam.range_start && exam.range_end && (
                <span className="muted">
                  {' '}
                  · {md(exam.range_start)}–{md(exam.range_end)}
                </span>
              )}
            </span>
            <span className="muted ep-range-hint">
              {start === null ? '주차를 눌러 범위를 바꿉니다(시작 주차, 끝 주차 차례로)' : `${start}주차부터. 끝 주차를 누르세요`}
            </span>
          </div>
          <div className="ep-weeks" role="group" aria-label="시험 범위 주차">
            {weeks.map((n) => {
              const inRange = start === null ? n >= exam.week_from && n <= exam.week_to : n === start
              const w = weekOf(n)
              return (
                <button
                  key={n}
                  type="button"
                  className={`${inRange ? 'in' : ''}${n === examWeek ? ' exam' : ''}${w?.is_current ? ' now' : ''}`}
                  aria-pressed={inRange}
                  title={`${n}주차${w?.start_date ? ` · ${md(w.start_date)}–${md(w.end_date)}` : ''}${n === examWeek ? ' · 시험 주' : ''}${w?.is_current ? ' · 이번 주' : ''}`}
                  onClick={() => clickWeek(n)}
                >
                  {n}주
                </button>
              )
            })}
          </div>
          {err && editing !== 'edit' && <p className="status status-error">{err}</p>}
        </>
      )}
    </section>
  )
}

// --- 시작 세 갈래 ------------------------------------------------------------------------------------------------------

type Flow = 'make' | 'summary' | 'download'

function Chooser({ onFlow }: { onFlow: (f: Flow) => void }) {
  return (
    <div className="ep-chooser">
      <p className="ep-chooser-q">아직 이 범위의 시험 대비 노트가 없습니다. 어떻게 시작할까요?</p>
      <div className="ep-chooser-grid">
        <button type="button" className="ep-choice ep-choice-main" onClick={() => onFlow('make')}>
          <span className="ep-choice-icon" aria-hidden>
            +
          </span>
          <strong>사이트에서 요약 노트 만들기</strong>
          <span className="muted">시험 범위 자료를 모아 다모아가 정리</span>
        </button>
        <button type="button" className="ep-choice" onClick={() => onFlow('summary')}>
          <span className="ep-choice-icon" aria-hidden>
            ↑
          </span>
          <strong>요약 추가</strong>
          <span className="muted">Notion·Google Docs·GoodNotes에서 만든 요약 올리기</span>
        </button>
        <button type="button" className="ep-choice" onClick={() => onFlow('download')}>
          <span className="ep-choice-icon" aria-hidden>
            ↓
          </span>
          <strong>범위 자료 내려받기</strong>
          <span className="muted">강의 자료·내 필기를 받아 직접 정리</span>
        </button>
      </div>
    </div>
  )
}

function MakeFlow({
  courseId,
  range,
  files,
  onDone,
}: {
  courseId: string
  range: [number, number] | null
  files: FileItem[]
  onDone: () => void
}) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const go = () => {
    setError(null)
    runAuto(queryClient, courseId, { force: true }).catch((e: Error) => setError(e.message))
    onDone()
  }
  return (
    <div className="ep-flow">
      <p className="ep-flow-q">이 범위로 만들까요?</p>
      <p className="muted">
        {range ? `시험 범위 ${rangeText(range[0], range[1])}` : '학기 전체'} 안의 강의 자료, 내 필기, 녹음 출제 암시를 읽어 단원별로 정리합니다.
        다모아는 과목마다 학기 노트 하나를 정리하고, 여기서는 시험 범위에 드는 단원만 보여 줍니다. 범위는 위에서 바로 고칠 수 있습니다.
      </p>
      {files.length > 0 ? (
        <div className="ep-chips" aria-label="범위 안 자료">
          {files.slice(0, 12).map((f) => (
            <span key={f.id} className="ep-chip" title={f.filename}>
              {f.week_no !== null ? `${f.week_no}주 · ` : ''}
              {f.filename}
            </span>
          ))}
          {files.length > 12 && <span className="ep-chip">외 {files.length - 12}개</span>}
        </div>
      ) : (
        <p className="notice">이 범위에 글이 있는 자료가 아직 없습니다. 자료 탭에서 올리거나 eClass 강의 자료를 가져오면 정리할 수 있습니다.</p>
      )}
      <div className="ep-actions">
        <button type="button" className="primary" disabled={files.length === 0 || isRunning(courseId)} onClick={go}>
          이 범위로 만들기
        </button>
        <button type="button" onClick={onDone}>
          취소
        </button>
      </div>
      {error && <p className="status status-error">{error}</p>}
    </div>
  )
}

function SummaryFlow({ courseId, onDone }: { courseId: string; onDone: () => void }) {
  const queryClient = useQueryClient()
  const { busy, pick } = useUpload()
  const input = useRef<HTMLInputElement>(null)
  const [sent, setSent] = useState(0)
  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    const n = e.target.files?.length ?? 0
    pick(e.target.files, {
      courseId,
      after: async (files) => {
        await Promise.all(files.map((f) => setMaterialKind(f.id, 'SUMMARY')))
        void queryClient.invalidateQueries({ queryKey: ['summaries', courseId] })
        void queryClient.invalidateQueries({ queryKey: ['course', courseId] })
      },
    })
    e.target.value = ''
    setSent(n)
  }
  return (
    <div className="ep-flow">
      <p className="ep-flow-q">요약 추가</p>
      <p className="muted">
        Notion, Google Docs, GoodNotes에서 정리한 요약을 PDF, Word, 그림 파일로 내보내 올려 주세요. 다모아가 글을 읽어 키워드를 뽑고, 같은 낱말이 나온
        이전 과목 자료를 이어 줍니다. 올린 파일은 자료 종류 &lsquo;내 요약&rsquo;으로 이 과목에 들어갑니다.
      </p>
      <div className="ep-actions">
        <button type="button" className="primary" disabled={busy} onClick={() => input.current?.click()}>
          요약 파일 고르기
        </button>
        <button type="button" onClick={onDone}>
          {sent > 0 ? '닫기' : '취소'}
        </button>
        <input ref={input} type="file" multiple hidden accept=".pdf,.docx,.doc,.md,.txt,.png,.jpg,.jpeg,.hwp,.hwpx,.pptx" onChange={onPick} />
      </div>
      {sent > 0 && <p className="status status-ok">{sent}개를 올리는 중입니다. 글을 다 읽으면 아래 &lsquo;다모아가 읽은 키워드&rsquo;에 보입니다.</p>}
    </div>
  )
}

function templateBlocks(courseName: string, title: string, sections: NoteSection[], range: [number, number] | null): Block[] {
  const blocks: Block[] = [{ t: 'title', text: `${courseName} ${title} 요약` }]
  blocks.push({ t: 'p', text: `${range ? `시험 범위 ${rangeText(range[0], range[1])}` : '학기 전체'} · 다모아 요약 틀. 정리한 뒤 다모아 '요약 추가'로 올리면 키워드를 이전 과목과 이어 줍니다.`, muted: true })
  if (sections.length === 0 && range) {
    for (let w = range[0]; w <= range[1]; w++) {
      blocks.push({ t: 'h2', text: `${w}주차` })
      blocks.push({ t: 'list', ordered: false, items: [{ text: '핵심 개념:' }, { text: '수식:' }, { text: '헷갈리는 것:' }] })
    }
    return blocks
  }
  for (const s of sections) {
    blocks.push({ t: 'h2', text: `${s.week_from !== null ? `${rangeText(s.week_from, s.week_to ?? s.week_from)} · ` : ''}${s.title}` })
    const words = s.terms.slice(0, MAX_ITEMS).map((t) => t.name)
    const forms = s.formulas.slice(0, MAX_ITEMS).map((f) => `${f.name}: ${f.expr}`)
    blocks.push({
      t: 'list',
      ordered: false,
      items: [
        { text: `핵심 개념: ${words.join(', ')}` },
        ...(forms.length > 0 ? [{ text: `수식: ${forms.join(' / ')}` }] : []),
        { text: '내 말로 정리:' },
        { text: '헷갈리는 것:' },
      ],
    })
  }
  return blocks
}

function DownloadFlow({
  course,
  title,
  range,
  sections,
  files,
  onSummary,
  onDone,
}: {
  course: CourseDetail
  title: string
  range: [number, number] | null
  sections: NoteSection[]
  files: FileItem[]
  onSummary: () => void
  onDone: () => void
}) {
  const b = useBundle()
  const [got, setGot] = useState<string[]>([])
  const lectures = files.filter(isLecture)
  const mine = files.filter((f) => !isLecture(f))
  const base = `${course.name} ${title}`
  const zip = () => {
    const plan = makePlan([
      { name: '강의 자료', files: lectures },
      { name: '내 필기', files: mine },
    ])
    b.start(plan, safeFileName(`${base} 범위 자료`, 'zip', '범위 자료'), 'exam')
    setGot((g) => [...new Set([...g, `${range ? rangeText(range[0], range[1]) : '학기'} 강의 자료·내 필기 .zip`])])
  }
  const template = (kind: 'md' | 'docx') => {
    const blocks = templateBlocks(course.name, title, sections, range)
    if (kind === 'md') downloadData(blocksToMarkdown(blocks), safeFileName(`${base} 요약 틀`, 'md', '요약 틀'), MIME.md)
    else downloadData(blocksToDocx(blocks, `${base} 요약 틀`), safeFileName(`${base} 요약 틀`, 'docx', '요약 틀'), MIME.docx)
    setGot((g) => [...new Set([...g, `요약 틀 .${kind}`])])
  }
  return (
    <div className="ep-flow">
      <p className="ep-flow-q">범위 자료 내려받기</p>
      <p className="muted">
        {range ? `시험 범위 ${rangeText(range[0], range[1])}` : '학기 전체'}의 강의 자료 {lectures.length}개와 내 필기·요약·그 밖 자료 {mine.length}개를 압축 파일
        하나로 받습니다. 요약 틀에는 범위 단원과 핵심 개념이 들어 있습니다.
      </p>
      <div className="ep-actions">
        <button type="button" className="primary" disabled={b.busy || files.length === 0} onClick={zip}>
          자료 받기(.zip)
        </button>
        <button type="button" onClick={() => template('docx')}>
          요약 틀 Word
        </button>
        <button type="button" onClick={() => template('md')}>
          요약 틀 Markdown
        </button>
        <button type="button" onClick={onDone}>
          닫기
        </button>
      </div>
      <BundleStatus b={b} />
      {got.length > 0 && (
        <div className="ep-got">
          <p className="ep-ok">내려받았어요</p>
          <ul>
            {got.map((g) => (
              <li key={g}>✓ {g}</li>
            ))}
          </ul>
          <p className="muted">GoodNotes, Notion 같은 앱에서 정리한 뒤 &lsquo;요약 추가&rsquo;로 올리면 이 칸에 들어가고, 키워드도 이전 과목과 이어집니다.</p>
          <button type="button" className="primary" onClick={onSummary}>
            요약 추가로 이어가기
          </button>
        </div>
      )}
    </div>
  )
}

function Summaries({ courseId, onWord, showLinks }: { courseId: string; onWord: (w: string, at: DOMRect, links: TermLink[]) => void; showLinks: boolean }) {
  const q = useQuery({
    queryKey: ['summaries', courseId],
    queryFn: () => getSummaries(courseId),
    refetchInterval: (query) => {
      const rows = query.state.data
      const fresh = rows?.some((r) => !r.has_text && Date.now() - new Date(r.created_at).getTime() < 10 * 60_000)
      return fresh ? 5000 : false
    },
  })
  if (!q.data || q.data.length === 0) return null
  return (
    <div className="ep-summaries">
      {q.data.map((s) => (
        <div key={s.file_id} className="ep-summary">
          <Link to={`/files/${s.file_id}`} className="ep-summary-file">
            내 요약 · {s.filename}
          </Link>
          {!s.has_text ? (
            <p className="muted">글을 읽는 중이거나 글을 읽을 수 없는 파일입니다.</p>
          ) : s.keywords.length === 0 ? (
            <p className="muted">읽은 키워드가 없습니다.</p>
          ) : (
            <div className="ep-kw">
              <span className="ep-kw-head">다모아가 읽은 키워드</span>
              {s.keywords.map((k) =>
                k.links.length > 0 ? (
                  <button
                    key={k.word}
                    type="button"
                    className={`ep-chip ep-chip-link${showLinks ? ' on' : ''}`}
                    onClick={(e) => onWord(k.word, e.currentTarget.getBoundingClientRect(), k.links)}
                  >
                    {k.word} <span className="muted">· {k.links[0].course_name}{k.links.length > 1 ? ` 외 ${k.links.length - 1}` : ''}</span>
                  </button>
                ) : (
                  <span key={k.word} className="ep-chip">
                    {k.word} <span className="muted">· 처음 나온 개념</span>
                  </span>
                ),
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// --- 오른쪽 열 ---------------------------------------------------------------------------------------------------------

function csvTemplate(kind: CardKind): void {
  const pair = CARD_KIND[kind].pair ?? ['앞', '뒤']
  const sample: Record<string, string> = { vocab: 'NeRF,색·밀도를 내는 신경망', formula: '벨만 방정식,"Q(s,a) = r + γ max Q(s\',a\')"', flashcard: '앞면,뒷면', quiz: '문제,답' }
  const body = `﻿${pair.join(',')}\n${sample[kind] ?? '앞,뒤'}\n`
  downloadData(body, safeFileName(`다모아 ${CARD_KIND[kind].label} 틀`, 'csv', '틀'), MIME.csv)
}

function ImportForm({ courseId, kind, onDone }: { courseId: string; kind: CardKind; onDone: () => void }) {
  const queryClient = useQueryClient()
  const [title, setTitle] = useState(CARD_KIND[kind].label)
  const [source, setSource] = useState<'quizlet' | 'anki' | 'csv'>('quizlet')
  const [text, setText] = useState('')
  const save = useMutation({
    mutationFn: () => importCard(courseId, { kind, title, text, source }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cards', courseId] })
      onDone()
    },
  })
  const fromFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (f) {
      setText(await f.text())
      if (/\.csv$/i.test(f.name)) setSource('csv')
    }
    e.target.value = ''
  }
  return (
    <div className="ep-form">
      <label>
        칸 이름 <input value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <div className="ep-seg" role="radiogroup" aria-label="가져온 곳">
        {(['quizlet', 'anki', 'csv'] as const).map((s) => (
          <button key={s} type="button" role="radio" aria-checked={source === s} className={source === s ? 'active' : ''} onClick={() => setSource(s)}>
            {s === 'quizlet' ? 'Quizlet' : s === 'anki' ? 'Anki' : 'CSV'}
          </button>
        ))}
      </div>
      <p className="muted ep-form-hint">
        {source === 'quizlet'
          ? "Quizlet 세트에서 '내보내기'를 누르고 나온 글을 그대로 붙여 넣어 주세요(낱말과 뜻 사이 탭, 줄마다 하나)."
          : source === 'anki'
            ? "Anki에서 '노트를 일반 텍스트로 내보내기'한 .txt 내용을 붙여 넣거나 파일을 골라 주세요."
            : '다모아 틀(.csv)이나 표 프로그램에서 저장한 CSV를 고르거나 붙여 넣어 주세요. 첫 열이 앞, 둘째 열이 뒤입니다.'}
      </p>
      <textarea rows={5} value={text} onChange={(e) => setText(e.target.value)} placeholder={'낱말\t뜻\n낱말\t뜻'} aria-label="붙여 넣을 글" />
      <div className="ep-actions">
        <label className="ep-file-pick">
          파일에서 읽기
          <input type="file" accept=".txt,.csv,.tsv" hidden onChange={(e) => void fromFile(e)} />
        </label>
        <button type="button" className="primary" disabled={!text.trim() || !title.trim() || save.isPending} onClick={() => save.mutate()}>
          가져오기
        </button>
        <button type="button" onClick={onDone}>
          그만두기
        </button>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </div>
  )
}

function CardEditor({ courseId, kind, card, onDone }: { courseId: string; kind: CardKind; card?: Card; onDone: () => void }) {
  const queryClient = useQueryClient()
  const pair = CARD_KIND[kind].pair
  const [title, setTitle] = useState(card?.title ?? CARD_KIND[kind].label)
  const [body, setBody] = useState(card?.body ?? '')
  const [items, setItems] = useState<CardItem[]>(card?.items.length ? card.items : [{ front: '', back: '' }])
  const save = useMutation({
    mutationFn: () => {
      const clean = items.filter((i) => i.front.trim() || i.back.trim())
      return card ? editCard(card.id, { title, body, items: clean }) : addCard(courseId, { kind, title, body, items: clean })
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cards', courseId] })
      onDone()
    },
  })
  return (
    <div className="ep-form">
      <label>
        칸 이름 <input value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} />
      </label>
      {pair ? (
        <div className="ep-pairs">
          <div className="ep-pair ep-pair-head">
            <span>{pair[0]}</span>
            <span>{pair[1]}</span>
          </div>
          {items.map((it, i) => (
            <div key={i} className="ep-pair">
              <input value={it.front} aria-label={`${i + 1}번 ${pair[0]}`} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, front: e.target.value } : x)))} />
              <input value={it.back} aria-label={`${i + 1}번 ${pair[1]}`} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, back: e.target.value } : x)))} />
              <button type="button" className="link-button" aria-label={`${i + 1}번 빼기`} onClick={() => setItems(items.filter((_, j) => j !== i))}>
                빼기
              </button>
            </div>
          ))}
          <button type="button" className="link-button" onClick={() => setItems([...items, { front: '', back: '' }])}>
            + 줄 더하기
          </button>
        </div>
      ) : (
        <textarea
          rows={4}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          placeholder={kind === 'link' ? '주소를 한 줄에 하나씩(예: 강의 영상, 참고 글)' : '메모'}
          aria-label="내용"
        />
      )}
      <div className="ep-actions">
        <button type="button" className="primary" disabled={!title.trim() || save.isPending} onClick={() => save.mutate()}>
          저장
        </button>
        <button type="button" onClick={onDone}>
          그만두기
        </button>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </div>
  )
}

function UserCard({ courseId, card }: { courseId: string; card: Card }) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [open, setOpen] = useState(false)
  const remove = useMutation({
    mutationFn: () => deleteCard(card.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['cards', courseId] }),
  })
  const meta = CARD_KIND[card.kind]
  const shown = open ? card.items : card.items.slice(0, 5)
  return (
    <section className="ep-card ep-side" aria-label={card.title}>
      <div className="ep-side-head">
        <strong>{card.title}</strong>
        <span className="ep-pill">{card.source === 'user' ? meta.label : SOURCE_LABEL[card.source]}</span>
        <span className="ep-spacer" />
        <button type="button" className="link-button" onClick={() => setEditing(!editing)}>
          고치기
        </button>
        <button
          type="button"
          className="link-button"
          disabled={remove.isPending}
          onClick={() => window.confirm(`'${card.title}' 칸을 지울까요?`) && remove.mutate()}
        >
          지우기
        </button>
      </div>
      {editing ? (
        <CardEditor courseId={courseId} kind={card.kind} card={card} onDone={() => setEditing(false)} />
      ) : meta.pair ? (
        card.items.length === 0 ? (
          <p className="muted">비어 있어요</p>
        ) : (
          <>
            <dl className="ep-items">
              {shown.map((it, i) => (
                <div key={i}>
                  <dt>{it.front}</dt>
                  <dd className={card.kind === 'formula' ? 'ep-code' : ''}>{it.back}</dd>
                </div>
              ))}
            </dl>
            {card.items.length > 5 && (
              <button type="button" className="link-button" onClick={() => setOpen(!open)}>
                {open ? '접기' : `${card.items.length - 5}개 더 보기`}
              </button>
            )}
          </>
        )
      ) : card.kind === 'link' ? (
        <ul className="ep-links">
          {card.body
            .split('\n')
            .map((l) => l.trim())
            .filter(Boolean)
            .map((l, i) => (
              <li key={i}>{/^https?:\/\//.test(l) ? <a href={l} target="_blank" rel="noreferrer">{l}</a> : l}</li>
            ))}
        </ul>
      ) : (
        <p className="ep-memo">{card.body || <span className="muted">비어 있어요</span>}</p>
      )}
    </section>
  )
}

function SideColumn({
  courseId,
  sections,
  lectures,
  cards,
  links,
  onWord,
  onMake,
  rangeLabel,
}: {
  courseId: string
  sections: NoteSection[]
  lectures: FileItem[]
  cards: Card[]
  links: LinkMap | undefined
  onWord: (w: string, at: DOMRect, links: TermLink[]) => void
  onMake: () => void
  rangeLabel: string
}) {
  const [adding, setAdding] = useState<{ kind: CardKind; how: 'make' | 'import' } | null>(null)
  const [kind, setKind] = useState<CardKind>('formula')
  const terms = sections.flatMap((s) => s.terms.slice(0, MAX_ITEMS))
  const formulas = sections.flatMap((s) => s.formulas.slice(0, MAX_ITEMS))
  const linkPill = (name: string) => {
    const ls = links?.[name]
    if (!ls || ls.length === 0) return null
    return (
      <button type="button" className="ep-pill ep-pill-warn ep-pill-btn" onClick={(e) => onWord(name, e.currentTarget.getBoundingClientRect(), ls)}>
        연결
      </button>
    )
  }
  return (
    <div className="ep-side-col">
      <section className="ep-card ep-side" aria-label="단어장·시험 범위">
        <div className="ep-side-head">
          <strong>단어장 · {rangeLabel}</strong>
          {terms.length > 0 && <span className="ep-pill">다모아에서 작성</span>}
        </div>
        {terms.length === 0 ? (
          <>
            <p className="muted ep-center">비어 있어요</p>
            <div className="ep-trio">
              <button type="button" onClick={onMake}>
                <strong>단어장 만들기</strong>
                <span className="muted">노트 키워드로 자동</span>
              </button>
              <button type="button" onClick={() => setAdding({ kind: 'vocab', how: 'import' })}>
                <strong>단어장 추가</strong>
                <span className="muted">Quizlet·Anki</span>
              </button>
              <button type="button" onClick={() => csvTemplate('vocab')}>
                <strong>템플릿 받기</strong>
                <span className="muted">.csv</span>
              </button>
            </div>
          </>
        ) : (
          <>
            <dl className="ep-items">
              {terms.map((t, i) => (
                <div key={i}>
                  <dt>{t.name}</dt>
                  <dd>
                    {t.text} {linkPill(t.name)}
                  </dd>
                </div>
              ))}
            </dl>
            <div className="ep-side-foot">
              <button type="button" className="link-button" onClick={() => setAdding({ kind: 'vocab', how: 'import' })}>
                Quizlet·Anki에서 더하기
              </button>
              <button type="button" className="link-button" onClick={() => csvTemplate('vocab')}>
                템플릿 받기(.csv)
              </button>
            </div>
          </>
        )}
        {adding?.kind === 'vocab' && adding.how === 'import' && <ImportForm courseId={courseId} kind="vocab" onDone={() => setAdding(null)} />}
      </section>

      <section className="ep-card ep-side" aria-label="수식 모음">
        <div className="ep-side-head">
          <strong>수식 모음</strong>
          {formulas.length > 0 && <span className="ep-pill">다모아에서 작성</span>}
        </div>
        {formulas.length === 0 ? (
          <p className="muted">범위 안 자료에 수식이 나오면 여기에 모입니다.</p>
        ) : (
          <dl className="ep-items ep-formulas">
            {formulas.map((f, i) => (
              <div key={i}>
                <dt>
                  {f.name} {linkPill(f.name)}
                </dt>
                <dd className="ep-code">{f.expr}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>

      <section className="ep-card ep-side" aria-label="강의 자료">
        <div className="ep-side-head">
          <strong>강의 자료</strong>
          {lectures.some((f) => f.origin === 'LMS_MATERIAL') && <span className="ep-pill ep-pill-ok">eClass에서 자동</span>}
        </div>
        {lectures.length === 0 ? (
          <p className="muted">이 범위에 강의 자료가 없습니다.</p>
        ) : (
          <ul className="ep-files">
            {lectures.slice(0, 8).map((f) => (
              <li key={f.id}>
                <Link to={`/files/${f.id}`} title={f.filename}>
                  <span className="ep-file-name">{f.filename}</span>
                  <span className="muted">{f.week_no !== null ? `${f.week_no}주차` : '주차 없음'}</span>
                </Link>
              </li>
            ))}
            {lectures.length > 8 && <li className="muted">외 {lectures.length - 8}개(자료 탭에서 모두 보기)</li>}
          </ul>
        )}
      </section>

      {cards.map((c) => (
        <UserCard key={c.id} courseId={courseId} card={c} />
      ))}

      <section className="ep-card ep-side ep-add" aria-label="칸 더 추가하기">
        <div className="ep-side-head">
          <strong>칸 더 추가하기</strong>
          <span className="muted">이 과목에만</span>
        </div>
        <div className="ep-seg ep-kinds" role="radiogroup" aria-label="칸 종류">
          {ADD_KINDS.map((k) => (
            <button key={k} type="button" role="radio" aria-checked={kind === k} className={kind === k ? 'active' : ''} onClick={() => setKind(k)}>
              {CARD_KIND[k].label}
            </button>
          ))}
        </div>
        <div className="ep-trio ep-trio-small">
          <button type="button" onClick={() => setAdding({ kind, how: 'make' })}>
            + 여기서 만들기
          </button>
          <button type="button" disabled={!CARD_KIND[kind].pair} title={CARD_KIND[kind].pair ? undefined : '앞·뒤 짝이 있는 칸만 가져올 수 있습니다'} onClick={() => setAdding({ kind, how: 'import' })}>
            ⇪ 가져오기
          </button>
          <button type="button" disabled={!CARD_KIND[kind].pair} title={CARD_KIND[kind].pair ? undefined : '앞·뒤 짝이 있는 칸만 틀이 있습니다'} onClick={() => csvTemplate(kind)}>
            ⇩ 틀 받기
          </button>
        </div>
        {adding && adding.kind !== 'vocab' && adding.how === 'import' && <ImportForm courseId={courseId} kind={adding.kind} onDone={() => setAdding(null)} />}
        {adding && adding.how === 'make' && <CardEditor courseId={courseId} kind={adding.kind} onDone={() => setAdding(null)} />}
      </section>
    </div>
  )
}

// --- 화면 ------------------------------------------------------------------------------------------------------------

export default function ExamPrep({ course, mode }: { course: CourseDetail; mode: PrepMode }) {
  const id = course.id
  const notesQ = useQuery({ queryKey: ['course-notes', id], queryFn: () => getNotes(id) })
  const examsQ = useQuery({ queryKey: ['exams', id], queryFn: () => getExams(id) })
  const cardsQ = useQuery({ queryKey: ['cards', id], queryFn: () => getCards(id) })
  const [picked, setPicked] = useState<string | 'all' | null>(null)
  const [showLinks, setShowLinks] = useState(false)
  const [flow, setFlow] = useState<Flow | null>(null)
  const [pop, setPop] = useState<LinkPop | null>(null)
  const currentWeek = course.weeks.find((w) => w.is_current)?.week_no ?? null
  const [week, setWeek] = useState<number | null>(null)

  const exams = examsQ.data?.exams ?? []
  const exam = picked === 'all' ? undefined : (exams.find((e) => e.id === picked) ?? defaultExam(exams, currentWeek))
  const pickAll = picked === 'all' || (exams.length === 0 && examsQ.isSuccess)
  const rFrom = mode === 'exam' && exam && !pickAll ? exam.week_from : null
  const rTo = mode === 'exam' && exam && !pickAll ? exam.week_to : null
  const range = useMemo<[number, number] | null>(() => (rFrom !== null && rTo !== null ? [rFrom, rTo] : null), [rFrom, rTo])

  const note = notesQ.data?.note
  const weekList = useMemo(() => course.weeks.map((w) => w.week_no), [course.weeks])
  const shownWeek = mode === 'week' ? (week ?? currentWeek ?? weekList[weekList.length - 1] ?? 1) : null
  const sections = useMemo(() => {
    if (!note) return []
    const inRange = range ? note.sections.flatMap((s) => rangeSection(s, range) ?? []) : note.sections
    return shownWeek === null ? inRange : inRange.flatMap((s) => weekSection(s, shownWeek) ?? [])
  }, [note, range, shownWeek])

  // 강의 자료 칸은 원본을 아직 못 받은 파일도 보이고, 정리·내려받기에는 내용이 있는 파일만 쓴다
  const allFiles = useMemo(() => courseFiles(course), [course])
  const filesIn = useMemo(
    () =>
      allFiles.filter((f) =>
        shownWeek !== null ? f.week_no === shownWeek : range ? f.week_no !== null && f.week_no >= range[0] && f.week_no <= range[1] : true,
      ),
    [allFiles, range, shownWeek],
  )
  const lectures = filesIn.filter(isLecture)
  const usable = useMemo(() => filesIn.filter((f) => f.has_content), [filesIn])

  const words = useMemo(() => sectionWords(sections), [sections])
  const linksQ = useQuery({
    queryKey: ['term-links', id, words.join('|')],
    queryFn: () => getLinks(id, words),
    enabled: showLinks && words.length > 0,
    staleTime: 5 * 60_000,
  })
  const linked = showLinks ? linksQ.data : undefined
  const marks = useMemo(
    () =>
      linked
        ? {
            words: Object.keys(linked),
            onWord: (w: string, at: DOMRect) => setPop({ word: w, at, links: linked[w] ?? [] }),
          }
        : null,
    [linked],
  )
  const openWord = (w: string, at: DOMRect, ls: TermLink[]) => setPop({ word: w, at, links: ls })

  const rangeLabel = shownWeek !== null ? `${shownWeek}주차` : range ? rangeText(range[0], range[1]) : '학기 전체'
  const title = mode === 'week' ? `${shownWeek}주차` : exam && !pickAll ? exam.name : '학기 전체'
  const cited = useMemo(() => {
    const seen = new Map<string, string>()
    for (const s of sections)
      for (const b of s.blocks)
        for (const src of b.sources) if (src.kind !== 'external_ai' && !seen.has(src.file_id)) seen.set(src.file_id, src.filename)
    return [...seen.entries()]
  }, [sections])
  const outside =
    range && note
      ? (() => {
          const count = (list: NoteSection[]) => list.reduce((n, s) => n + s.blocks.length, 0)
          const out = count(note.sections) - count(sections)
          return out > 0 ? `범위 밖 주차 문단 ${out}개는 넣지 않았어요(학기 전체에서 보임).` : undefined
        })()
      : undefined

  const wIdx = shownWeek !== null ? weekList.indexOf(shownWeek) : -1
  const wInfo = shownWeek !== null ? course.weeks.find((w) => w.week_no === shownWeek) : undefined

  return (
    <div className="ep">
      <div className="ep-top">
        <span className="muted">{mode === 'exam' ? '다가오는 시험 범위만 모아 한 번에' : '주차를 넘기며 그 주 노트 보기'}</span>
        <span className="ep-spacer" />
        <label className="ep-toggle">
          <input type="checkbox" checked={showLinks} onChange={(e) => setShowLinks(e.target.checked)} />
          <span>이전 과목과 연결 보기</span>
        </label>
        {showLinks && linksQ.isFetching && <span className="muted ep-small">찾는 중…</span>}
        {showLinks && linksQ.isSuccess && words.length > 0 && (
          <span className="muted ep-small">{Object.keys(linksQ.data).length > 0 ? `낱말 ${Object.keys(linksQ.data).length}개 연결` : '연결된 낱말 없음'}</span>
        )}
      </div>

      {mode === 'exam' &&
        (examsQ.data ? (
          examsQ.data.has_weeks ? (
            <ExamCard course={course} state={examsQ.data} exam={exam} pickAll={pickAll} onPick={(x) => setPicked(x)} />
          ) : null
        ) : examsQ.error ? (
          <p className="status status-error">시험 목록을 불러오지 못했습니다. {examsQ.error.message}</p>
        ) : (
          <p className="placeholder">시험 목록을 불러오는 중…</p>
        ))}

      <div className="ep-grid">
        <section className="ep-card ep-note" aria-label={mode === 'exam' ? '시험 대비 요약 노트' : '주차별 요약 노트'}>
          <div className="ep-note-head">
            <strong>{mode === 'exam' ? '시험 대비 요약 노트' : '주차별 요약 노트'}</strong>
            {sections.length > 0 && <span className="ep-pill">다모아에서 작성</span>}
            {mode === 'exam' && sections.length > 0 && <span className="muted ep-small">{rangeLabel}만 정리됨</span>}
            <span className="ep-spacer" />
            {mode === 'week' && weekList.length > 0 ? (
              <span className="ep-weeknav">
                <button type="button" disabled={wIdx <= 0} onClick={() => setWeek(weekList[wIdx - 1])} aria-label="앞 주차">
                  ‹
                </button>
                <strong>
                  {shownWeek}주차
                  {wInfo?.start_date && (
                    <span className="muted">
                      {' '}
                      {md(wInfo.start_date)}–{md(wInfo.end_date)}
                    </span>
                  )}
                  {wInfo?.is_current && <span className="ep-pill">이번 주</span>}
                </strong>
                <button type="button" disabled={wIdx < 0 || wIdx >= weekList.length - 1} onClick={() => setWeek(weekList[wIdx + 1])} aria-label="다음 주차">
                  ›
                </button>
              </span>
            ) : flow ? (
              <button type="button" className="ep-mini" onClick={() => setFlow(null)}>
                처음으로
              </button>
            ) : (
              <>
                <button type="button" className="ep-mini" onClick={() => setFlow('summary')}>
                  요약 추가
                </button>
                <button type="button" className="ep-mini" onClick={() => setFlow('download')}>
                  범위 자료 내려받기
                </button>
              </>
            )}
          </div>
          {mode === 'exam' && !flow && cited.length > 0 && (
            <div className="ep-chips ep-cited" aria-label="정리에 쓴 자료">
              <span className="muted">정리에 쓴 자료</span>
              {cited.slice(0, 6).map(([fid, name]) => (
                <Link key={fid} to={`/files/${fid}`} className="ep-chip" title={name}>
                  {name}
                </Link>
              ))}
              {cited.length > 6 && <span className="ep-chip">외 {cited.length - 6}개</span>}
            </div>
          )}
          {mode === 'exam' && !flow && <Summaries courseId={id} onWord={openWord} showLinks={showLinks} />}
          {flow === 'make' ? (
            <MakeFlow courseId={id} range={range} files={usable} onDone={() => setFlow(null)} />
          ) : flow === 'summary' ? (
            <SummaryFlow courseId={id} onDone={() => setFlow(null)} />
          ) : flow === 'download' ? (
            <DownloadFlow course={course} title={title} range={range} sections={sections} files={usable} onSummary={() => setFlow('summary')} onDone={() => setFlow(null)} />
          ) : (
            <LinkMarksContext.Provider value={marks}>
              <CourseNotes
                courseId={id}
                embed={{
                  range,
                  week: shownWeek,
                  outside,
                  empty:
                    mode === 'exam' ? (
                      <Chooser onFlow={setFlow} />
                    ) : (
                      <p className="muted ep-empty">{shownWeek}주차 자료에서 나온 문단이 없습니다. 자료 탭에서 이 주차에 자료를 올리면 노트에 더해집니다.</p>
                    ),
                }}
              />
            </LinkMarksContext.Provider>
          )}
        </section>
        <SideColumn
          courseId={id}
          sections={sections}
          lectures={lectures}
          cards={cardsQ.data ?? []}
          links={linked}
          onWord={openWord}
          onMake={() => setFlow('make')}
          rangeLabel={rangeLabel}
        />
      </div>
      {pop && <LinkPopover pop={pop} onClose={() => setPop(null)} />}
    </div>
  )
}
