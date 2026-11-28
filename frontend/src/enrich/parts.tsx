// 파일 처리 결과 조각(11/26): 인식한 본문, 출제 암시 카드, 연관 자료, 처리 상태와 버튼.
// 미리보기 창(FilePreview)과 파일 화면(/files/:id)이 같이 쓴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { fileContentUrl } from '../api/client.ts'
import {
  formatTime,
  getHighlights,
  getProcessing,
  getRelatedFiles,
  guessBlanks,
  markTranscript,
  rebuildHighlights,
  recordRelatedOpen,
  requestHandwriting,
  revertProcessing,
  setVerdict,
  type Highlight,
  type Processing,
} from '../api/enrich.ts'
import { isImageName, runHandwriting } from './runner.ts'

const IMPORTANCE: Record<Highlight['importance'], string> = { high: '높음', mid: '중간', low: '낮음' }
const CONF = { high: '높음', mid: '중간', low: '낮음' } as const

// ⟦손글씨: …⟧, ⟦빈칸⟧, ⟦판독 불가⟧, "--- n쪽 ---"를 다르게 보인다(서버 docs/enrich.md '본문 표시')
const MARK = /⟦손글씨: ([^⟧]*)⟧|⟦빈칸⟧|⟦판독 불가⟧/g

function marked(line: string, key: number): ReactNode {
  const out: ReactNode[] = []
  let last = 0
  for (const m of line.matchAll(MARK)) {
    if (m.index > last) out.push(line.slice(last, m.index))
    if (m[1] !== undefined) {
      out.push(
        <mark key={`${key}-${m.index}`} className="en-hand" title="손글씨로 쓴 부분">
          {m[1]}
        </mark>,
      )
    } else if (m[0] === '⟦빈칸⟧') {
      out.push(<span key={`${key}-${m.index}`} className="en-blank">빈칸</span>)
    } else {
      out.push(<span key={`${key}-${m.index}`} className="en-unread">판독 불가</span>)
    }
    last = m.index + m[0].length
  }
  if (last < line.length) out.push(line.slice(last))
  return out
}

export function ProcessedText({ text }: { text: string }) {
  if (!text.trim()) return <p className="placeholder">뽑은 글자가 없습니다.</p>
  return (
    <div className="en-text" tabIndex={0} aria-label="본문">
      {text.split('\n').map((line, i) => {
        const page = /^--- (\d+)쪽 ---$/.exec(line)
        if (page) return <p key={i} className="en-page">{page[1]}쪽</p>
        return <p key={i}>{marked(line, i) || ' '}</p>
      })}
    </div>
  )
}

function statusText(p: Processing): string | null {
  if (p.kind === 'transcript') {
    const label = p.media_seconds ? `강의 녹음 전사본(${formatTime(p.media_seconds)})` : '강의 녹음 전사본'
    if (p.status === 'pending' || p.status === 'running') return `${label}, AI가 오타를 고치는 중(${p.pages_done}/${p.pages_total ?? '?'}조각)`
    if (p.status === 'failed') return `${label}, 오타 고치기 실패: ${p.error ?? ''}`
    return label
  }
  if (p.kind !== 'handwriting') return null
  if (p.status === 'pending') return '손글씨까지 읽을 차례입니다'
  if (p.status === 'running') return `손글씨까지 읽는 중(${p.pages_done}/${p.pages_total ?? '?'}쪽)`
  if (p.status === 'done') return '손글씨까지 읽었습니다'
  if (p.status === 'failed') return `읽지 못했습니다: ${p.error ?? ''}`
  if (p.status === 'skipped') return p.error ?? '이 파일은 읽지 않았습니다'
  return null
}

const canRead = (name: string) => isImageName(name) || name.toLowerCase().endsWith('.pdf')
const isTextName = (name: string) => /\.(txt|md|srt|vtt)$/i.test(name)

// 상태 한 줄과 버튼들. compact: 미리보기 창(자세히 보기 링크를 둔다)
export function ProcessingBar({ fileId, filename, compact }: { fileId: string; filename: string; compact?: boolean }) {
  const queryClient = useQueryClient()
  const q = useQuery({ queryKey: ['processing', fileId], queryFn: () => getProcessing(fileId), retry: false })
  const [error, setError] = useState<string | null>(null)
  const [progress, setProgress] = useState<string | null>(null)
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['processing', fileId] })
    void queryClient.invalidateQueries({ queryKey: ['highlights', fileId] })
    void queryClient.invalidateQueries({ queryKey: ['course'] })
  }
  const read = useMutation({
    mutationFn: async () => {
      setError(null)
      const p = await requestHandwriting(fileId)
      return runHandwriting(fileId, filename, (s) => setProgress(`${s.pages_done}/${s.pages_total ?? '?'}쪽`))
        .finally(() => setProgress(null))
        .then((r) => r ?? p)
    },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
    onSettled: refresh,
  })
  const act = useMutation({
    mutationFn: async (what: 'revert' | 'blanks' | 'transcript' | 'rebuild') => {
      setError(null)
      if (what === 'revert') return revertProcessing(fileId)
      if (what === 'blanks') return guessBlanks(fileId)
      if (what === 'transcript') return (await markTranscript(fileId, null, null)).processing
      return (await rebuildHighlights(fileId)).processing
    },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
    onSettled: () => {
      refresh()
      void queryClient.invalidateQueries({ queryKey: ['processing-pending'] }) // 전사본으로 보면 AI 교정이 이어진다
    },
  })
  const p = q.data
  if (!p) return q.error ? <p className="status status-error">{q.error.message}</p> : null
  const busy = read.isPending || act.isPending
  const status = statusText(p)
  return (
    <div className="en-bar">
      {status && <p className={p.status === 'failed' ? 'status status-error' : 'muted'}>{status}{progress ? ` ${progress}` : ''}</p>}
      {p.note && <p className="muted">{p.note}</p>}
      <div className="en-actions">
        {p.enabled && canRead(filename) && p.kind !== 'transcript' && p.status !== 'running' && (
          <button type="button" disabled={busy} onClick={() => read.mutate()}>
            {read.isPending ? '읽는 중…' : p.status === 'done' ? '손글씨 다시 읽기' : '손글씨까지 읽기'}
          </button>
        )}
        {p.enabled && p.blanks_found > 0 && (
          <button type="button" disabled={busy} onClick={() => act.mutate('blanks')}>
            빈칸 AI로 추측하기({p.blanks_found}곳)
          </button>
        )}
        {isTextName(filename) && p.kind !== 'transcript' && (
          <button type="button" disabled={busy} onClick={() => act.mutate('transcript')}>
            강의 녹음 전사본으로 보기
          </button>
        )}
        {p.kind === 'transcript' && (
          <button type="button" disabled={busy} onClick={() => act.mutate('rebuild')}>
            출제 암시 다시 찾기
          </button>
        )}
        {p.original_text !== null && (
          <button type="button" disabled={busy} onClick={() => act.mutate('revert')}>
            처리 전으로 되돌리기
          </button>
        )}
        {compact && (p.kind || p.original_text !== null) && (
          <Link className="button" to={`/files/${fileId}`}>
            자세히 보기
          </Link>
        )}
      </div>
      {error && <p className="status status-error">{error}</p>}
    </div>
  )
}

export function BlankGuesses({ p }: { p: Processing }) {
  if (p.blank_guesses.length === 0) return null
  return (
    <section className="card">
      <h2>AI가 추측한 빈칸</h2>
      <p className="muted">자료에 적힌 답이 아니라 AI의 추측입니다. 본문에는 넣지 않았습니다.</p>
      <ul className="plain en-guesses">
        {p.blank_guesses.map((g, i) => (
          <li key={i}>
            <span className="en-guess">{g.guess}</span>{g.confidence && <span className="muted"> (자신 {CONF[g.confidence]})</span>} <span className="muted">{g.context.replace('【?】', '[ ? ]')}</span>
            {g.basis && <span className="muted"> (근거: {g.basis})</span>}
          </li>
        ))}
      </ul>
    </section>
  )
}

export function HighlightCards({ fileId }: { fileId: string }) {
  const queryClient = useQueryClient()
  const q = useQuery({ queryKey: ['highlights', fileId], queryFn: () => getHighlights(fileId) })
  const vote = useMutation({
    mutationFn: ({ id, v }: { id: string; v: 'agree' | 'disagree' | null }) => setVerdict(id, v),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['highlights', fileId] }),
  })
  const cards = q.data ?? []
  if (q.isPending) return <p className="placeholder">불러오는 중…</p>
  if (cards.length === 0) return <p className="placeholder">교수님이 강조한 곳을 찾지 못했습니다.</p>
  return <HighlightList cards={cards} onVote={(id, v) => vote.mutate({ id, v })} />
}

export function HighlightList({
  cards,
  onVote,
  fileLink,
}: {
  cards: (Highlight & { filename?: string; week_no?: number | null })[]
  onVote?: (id: string, v: 'agree' | 'disagree' | null) => void
  fileLink?: boolean
}) {
  return (
    <ul className="plain en-cards">
      {cards.map((c) => (
        <li key={c.id} className={`en-card en-${c.importance}`}>
          <div className="en-card-head">
            <span className={`en-imp en-imp-${c.importance}`}>출제 가능성 {IMPORTANCE[c.importance]}</span>
            {c.start_sec !== null && <span className="muted">{formatTime(c.start_sec)}</span>}
            {c.concept && <span className="en-concept">{c.concept}</span>}
            {fileLink && c.filename && (
              <Link to={`/files/${c.file_id}`} className="muted">
                {c.week_no ? `${c.week_no}주차 · ` : ''}
                {c.filename}
              </Link>
            )}
          </div>
          <blockquote className="en-quote">“{c.quote}”</blockquote>
          {c.corrected && c.corrected !== c.quote && <p className="en-corrected">정리: {c.corrected}</p>}
          <p className="muted">{c.reason}</p>
          {onVote && (
            <div className="en-vote" role="group" aria-label="이 판단이 맞나요?">
              <button type="button" aria-pressed={c.verdict === 'agree'} onClick={() => onVote(c.id, c.verdict === 'agree' ? null : 'agree')}>
                맞아요
              </button>
              <button
                type="button"
                aria-pressed={c.verdict === 'disagree'}
                onClick={() => onVote(c.id, c.verdict === 'disagree' ? null : 'disagree')}
              >
                아니에요
              </button>
            </div>
          )}
        </li>
      ))}
    </ul>
  )
}

export function RelatedFiles({ fileId }: { fileId: string }) {
  const q = useQuery({ queryKey: ['related', fileId], queryFn: () => getRelatedFiles(fileId), staleTime: 60_000 })
  const list = q.data ?? []
  if (q.isPending) return <p className="placeholder">불러오는 중…</p>
  if (list.length === 0) return <p className="placeholder">개념이 겹치는 다른 자료가 아직 없습니다.</p>
  return (
    <ul className="plain en-related">
      {list.map((r) => (
        <li key={r.file_id}>
          <a href={fileContentUrl(r.file_id)} target="_blank" rel="noreferrer" onClick={() => recordRelatedOpen(fileId, r.file_id)}>
            {r.filename}
          </a>{' '}
          <span className="muted">
            {[r.term_name, r.course_name, r.week_no ? `${r.week_no}주차` : null].filter(Boolean).join(' · ') || '과목 없음'}
            {r.earlier && ' · 지난 학기'}
          </span>
          <span className="en-shared"> 겹치는 개념: {r.shared.join(', ')}</span>
        </li>
      ))}
    </ul>
  )
}
