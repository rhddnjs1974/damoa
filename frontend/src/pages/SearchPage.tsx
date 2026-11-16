// 검색 결과(11/16). 위쪽 검색창에서 Enter → /search?q=...
// M3(자료 탐색 성공률·시간): 검색 한 번마다 서버가 기록하고, 결과를 누르면 첫 클릭까지의 시간을 남긴다.
// 한 번의 '찾기 시도'(검색어를 여러 번 바꿔도)는 같은 session_key로 묶는다. 결과를 누르면 시도가 끝난다.
import { useQuery } from '@tanstack/react-query'
import { Fragment, useEffect, type MouseEvent, type ReactNode } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { track } from '../analytics.ts'
import { fileContentUrl, recordReuse, recordSearchClick, searchAll, type SearchHit, type SearchKind } from '../api/client.ts'

const TRY_IDLE_MS = 10 * 60 * 1000 // 10분 동안 아무것도 안 하면 새 시도로 본다
let tryKey: { key: string; at: number } | null = null

function sessionKey(): string {
  const now = Date.now()
  if (!tryKey || now - tryKey.at > TRY_IDLE_MS) tryKey = { key: crypto.randomUUID(), at: now }
  tryKey.at = now
  return tryKey.key
}

function endTry(): void {
  tryKey = null
}

const TABS: { kind: SearchKind | null; label: string }[] = [
  { kind: null, label: '전체' },
  { kind: 'file', label: '파일' },
  { kind: 'assignment', label: '과제' },
  { kind: 'module_item', label: '강의 자료' },
  { kind: 'course', label: '과목' },
]

function kindLabel(hit: SearchHit): string {
  if (hit.kind === 'file') return hit.origin === 'LMS_SUBMISSION' ? 'eClass 제출물' : '내 파일'
  return { assignment: '과제', module_item: '강의 자료', course: '과목' }[hit.kind]
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

// 검색어 낱말을 굵게(대소문자 무시)
function Highlight({ text, words }: { text: string; words: string[] }): ReactNode {
  if (words.length === 0) return text
  const pattern = new RegExp(`(${words.map(escapeRegExp).join('|')})`, 'gi')
  const lowered = new Set(words.map((w) => w.toLowerCase()))
  return text.split(pattern).map((part, i) =>
    lowered.has(part.toLowerCase()) ? <mark key={i}>{part}</mark> : <Fragment key={i}>{part}</Fragment>,
  )
}

function meta(hit: SearchHit): string {
  const parts: string[] = []
  if (hit.term_name) parts.push(hit.term_name)
  if (hit.course_name && hit.kind !== 'course') parts.push(hit.course_name)
  if (hit.week_no !== null) parts.push(`${hit.week_no}주차`)
  if (hit.when && hit.kind !== 'course') {
    const label = hit.kind === 'assignment' ? '마감' : '수정'
    parts.push(`${label} ${new Date(hit.when).toLocaleDateString('ko-KR')}`)
  }
  return parts.join(' · ')
}

function HitRow({ hit, rank, eventId, words }: { hit: SearchHit; rank: number; eventId: string | null; words: string[] }) {
  const onOpen = () => {
    if (eventId) recordSearchClick(eventId, hit, rank)
    // 지난 학기 파일을 검색해서 열면 자료 재사용(이번 학기 것은 서버가 거른다)
    if (hit.kind === 'file' && hit.has_content) recordReuse('file', hit.id, 'search')
    endTry()
  }
  // 가운데 버튼으로 새 탭에 연 것도 센다. 오른쪽 메뉴의 '새 탭에서 열기'는 열었는지 알 수 없어 세지 않는다(한계)
  const onAux = (e: MouseEvent) => {
    if (e.button === 1) onOpen()
  }
  const title = <Highlight text={hit.title} words={words} />
  // 원본을 열 수 있는 파일은 새 탭, 나머지는 과목 화면으로(과목이 없으면 원본 링크만)
  let main: ReactNode
  if (hit.kind === 'file' && hit.has_content) {
    main = (
      <a href={fileContentUrl(hit.id)} target="_blank" rel="noreferrer" onClick={onOpen} onAuxClick={onAux}>
        {title}
      </a>
    )
  } else if (hit.course_id) {
    main = (
      <Link to={`/courses/${hit.course_id}?via=search`} onClick={onOpen} onAuxClick={onAux}>
        {title}
      </Link>
    )
  } else {
    main = <span>{title}</span>
  }
  return (
    <li className="search-hit">
      <div className="search-hit-head">
        <span className="search-kind">{kindLabel(hit)}</span>
        <span className="search-title">{main}</span>
      </div>
      {meta(hit) && <div className="muted search-meta">{meta(hit)}</div>}
      {hit.snippet && hit.kind !== 'module_item' && (
        <p className="search-snippet">
          <Highlight text={hit.snippet} words={words} />
        </p>
      )}
      {hit.url && hit.kind !== 'file' && (
        <a className="search-external" href={hit.url} target="_blank" rel="noreferrer" onClick={onOpen} onAuxClick={onAux}>
          eClass에서 열기
        </a>
      )}
    </li>
  )
}

function SearchPage() {
  const [params, setParams] = useSearchParams()
  const q = (params.get('q') ?? '').trim()
  const kind = (params.get('kind') as SearchKind | null) ?? null
  const words = q.split(/\s+/).filter(Boolean)
  const location = useLocation()
  // 검색 기록(M3)은 '이 화면 항목' 하나에 한 번. 결과를 보고 뒤로 가기로 돌아오면 같은 history 항목(location.key)이라
  // 저장해 둔 결과와 기록을 다시 쓴다(새 행이 생겨 실패로 쌓이지 않게. 11/16 검토). 새 검색·탭 바꾸기는 새 항목이다
  const result = useQuery({
    queryKey: ['search', q, kind, location.key],
    queryFn: async () => {
      const r = await searchAll(q, kind, sessionKey())
      track('search', { kind: kind ?? 'all' }) // 검색어는 보내지 않는다
      return r
    },
    enabled: q.length > 0,
    staleTime: Infinity,
    gcTime: 30 * 60 * 1000,
    refetchOnWindowFocus: false,
    retry: false,
  })
  // 검색 화면을 떠나면 찾기 시도를 끝낸다(다른 화면에서 한참 있다가 다시 검색하면 새 시도)
  useEffect(() => () => endTry(), [])

  const setKind = (next: SearchKind | null) => {
    const p = new URLSearchParams(params)
    if (next) p.set('kind', next)
    else p.delete('kind')
    setParams(p)
  }

  return (
    <div className="page">
      <h1>검색</h1>
      {!q ? (
        <p className="placeholder">위쪽 검색창에 찾을 말을 넣고 Enter를 누르세요. 파일 이름과 본문, 과제, 강의 자료, 과목에서 찾습니다.</p>
      ) : (
        <>
          <p className="lead">
            "{q}" {result.data ? `결과 ${result.data.total}개` : ''}
            {result.data && result.data.total > result.data.results.length && ` 중 위의 ${result.data.results.length}개`}
          </p>
          <div className="tabs" role="tablist" aria-label="결과 종류">
            {TABS.map((t) => (
              <button
                key={t.label}
                type="button"
                role="tab"
                aria-selected={kind === t.kind}
                className={kind === t.kind ? 'active' : ''}
                onClick={() => setKind(t.kind)}
              >
                {t.label}
              </button>
            ))}
          </div>
          {result.isPending ? (
            <p className="placeholder">찾는 중…</p>
          ) : result.error ? (
            <p className="status status-error">
              검색하지 못했습니다. 잠시 뒤 다시 시도해 주세요.{' '}
              <button type="button" onClick={() => void result.refetch()}>
                다시 시도
              </button>
            </p>
          ) : result.data.results.length === 0 ? (
            <p className="placeholder">
              찾은 것이 없습니다. 낱말이 모두 들어 있는 것만 보여 줍니다. 띄어쓰기를 바꾸거나(예: "연결리스트" → "연결 리스트")
              낱말을 줄여 보세요.
            </p>
          ) : (
            <ul className="card search-list">
              {result.data.results.map((hit, i) => (
                <HitRow key={`${hit.kind}-${hit.id}`} hit={hit} rank={i + 1} eventId={result.data.event_id} words={words} />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  )
}

export default SearchPage
