// 유사 파일 정리함(11/16, 인수인계 9절 중복·버전 처리).
// 올릴 때 묻지 않고 전부 저장했고, 같은 내용이거나 판만 다른 파일 쌍을 여기 모은다.
// 쌍마다: 한쪽만 남기기(덮어쓰기, 다른 쪽은 백업함) / 버전으로 묶기(합치기) / 둘 다 남기기(이름 바꾸기) /
// 비슷하지 않음(11/19, 잘못 묶인 쌍. 파일은 그대로 두고 다시 묻지 않음, 맨 아래 칸에서 되돌림).
// 아무것도 지우지 않는다. 좌우 비교는 뽑아 둔 본문을 줄 단위로 맞대어 보여 준다(그림은 그림 둘을 나란히).
// 과목별 묶음(11/19, 팀원 피드백 4-4, 결정 5): 같은 과목 쌍은 그 과목 아래, 과목이 다른 쌍, 분류 안 된 파일이 낀 쌍.
// 주소 ?course=<id>면 그 과목 파일이 낀 쌍만, ?pair=<id>면 그 쌍으로 스크롤하고 강조한다(판단 창 '정리함에서 보기').
import { useIsMutating, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  comparePair,
  fileContentUrl,
  getBackups,
  getDismissedPairs,
  getSimilar,
  reopenPair,
  resolvePair,
  restoreFile,
  type ResolveAction,
  type SimilarFile,
  type SimilarPair,
} from '../api/client.ts'
import { courseLink, groupPairs, involvesCourse } from '../similar/groups.ts'
import DeleteFileButton from '../components/DeleteFileButton.tsx'
import { refreshAfterDecision } from '../upload/state.ts'

const KIND_LABEL = {
  same: () => '내용이 똑같음',
  similar: (score: number) => `본문 ${Math.round(score * 100)}% 겹침`,
  name: () => '이름이 같음(글자 비교 불가)',
}

function when(iso: string | null): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString('ko-KR', { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function size(bytes: number | null): string {
  if (bytes === null) return ''
  if (bytes < 1024) return `${bytes}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

function place(f: SimilarFile): string {
  if (!f.course_name) return '분류 안 됨'
  return f.week_no !== null ? `${f.course_name} · ${f.week_no}주차` : f.course_name
}

// 처리 뒤 목록을 다시 받을 때까지 버튼을 계속 막는다(먼저 풀리면 같은 쌍을 또 눌러 409가 남. 11/16 검토)
function refreshAll(queryClient: QueryClient): Promise<unknown> {
  refreshAfterDecision(queryClient)
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['similar'] }),
    queryClient.invalidateQueries({ queryKey: ['similar-backups'] }),
    queryClient.invalidateQueries({ queryKey: ['terms'] }),
    queryClient.invalidateQueries({ queryKey: ['versions'] }),
    queryClient.invalidateQueries({ queryKey: ['similar-dismissed'] }),
    queryClient.invalidateQueries({ queryKey: ['old-versions'] }),
  ])
}

const RESOLVE_KEY = ['similar-resolve']

function FileSide({ f, label, newest }: { f: SimilarFile; label: string; newest: boolean }) {
  return (
    <div className="similar-side">
      <div className="similar-side-head">
        <span className="similar-tag">{label}</span>
        {newest && <span className="badge badge-ok">최신</span>}
      </div>
      <div className="similar-name">
        {f.has_content ? (
          <a href={fileContentUrl(f.id)} target="_blank" rel="noreferrer">
            {f.filename}
          </a>
        ) : (
          f.filename
        )}
      </div>
      <dl className="similar-meta">
        <dt>수정</dt>
        <dd>{f.modified_at ? when(f.modified_at) : '모름'}</dd>
        <dt>올림</dt>
        <dd>{when(f.created_at)}</dd>
        <dt>자리</dt>
        <dd>{place(f)}</dd>
        <dt>크기</dt>
        <dd>
          {size(f.size_bytes)}
          {f.text_chars > 0 && ` · 글자 ${f.text_chars.toLocaleString('ko-KR')}`}
        </dd>
      </dl>
    </div>
  )
}

function CompareView({ pair }: { pair: SimilarPair }) {
  const bothImages = pair.a.is_image && pair.b.is_image
  const textual = pair.a.text_chars > 0 && pair.b.text_chars > 0
  const diff = useQuery({
    queryKey: ['similar-compare', pair.id],
    queryFn: () => comparePair(pair.id),
    enabled: textual && !bothImages,
  })
  if (bothImages) {
    return (
      <div className="compare-images">
        <img src={fileContentUrl(pair.a.id)} alt={`왼쪽: ${pair.a.filename}`} />
        <img src={fileContentUrl(pair.b.id)} alt={`오른쪽: ${pair.b.filename}`} />
      </div>
    )
  }
  if (!textual) {
    return <p className="muted">본문을 읽을 수 없는 형식이라 글자 비교를 할 수 없습니다. 각각 열어서 확인해 주세요.</p>
  }
  if (diff.isPending) return <p className="status status-pending">비교하는 중…</p>
  if (diff.error) return <p className="status status-error">{diff.error.message}</p>
  const { rows, same_ratio } = diff.data
  if (rows.length === 0) return <p className="muted">비교할 글자가 없습니다.</p>
  return (
    <div className="compare">
      <p className="muted">
        같은 줄 {Math.round(same_ratio * 100)}% · 바뀐 줄은 노랑, 한쪽에만 있는 줄은 빨강(왼쪽)·초록(오른쪽)
      </p>
      <div className="compare-table" role="table" aria-label="좌우 비교">
        {rows.map((r, i) =>
          r.kind === 'skip' ? (
            <div key={i} className="compare-skip" role="row">
              같은 줄 {r.skipped}개 접음
            </div>
          ) : (
            <div key={i} className={`compare-row compare-${r.kind}`} role="row">
              <div className="compare-cell" role="cell">{r.left ?? ''}</div>
              <div className="compare-cell" role="cell">{r.right ?? ''}</div>
            </div>
          ),
        )}
      </div>
    </div>
  )
}

function PairCard({ pair, focused = false }: { pair: SimilarPair; focused?: boolean }) {
  const queryClient = useQueryClient()
  const [comparing, setComparing] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [names, setNames] = useState({ a: pair.a.filename, b: pair.b.filename })
  const [mergeKeep, setMergeKeep] = useState<'a' | 'b'>(pair.newer ?? 'a')
  const resolve = useMutation({
    // 같은 파일을 품은 다른 카드를 동시에 처리하지 않도록, 하나라도 처리 중이면 모든 카드의 버튼을 막는다
    mutationKey: RESOLVE_KEY,
    mutationFn: (body: { action: ResolveAction; keep?: 'a' | 'b'; names?: { a?: string; b?: string } }) => resolvePair(pair.id, body),
    onSuccess: () => refreshAll(queryClient),
  })
  const busy = useIsMutating({ mutationKey: RESOLVE_KEY }) > 0
  const kindLabel = KIND_LABEL[pair.kind](pair.score)

  return (
    <li id={`pair-${pair.id}`} className={`card similar-card${focused ? ' similar-card-focus' : ''}`} tabIndex={focused ? -1 : undefined}>
      <div className="similar-head">
        <strong>{kindLabel}</strong>
        <button type="button" className="link-button" onClick={() => setComparing((v) => !v)}>
          {comparing ? '비교 닫기' : '좌우 비교 보기'}
        </button>
      </div>
      <div className="similar-sides">
        <FileSide f={pair.a} label="왼쪽" newest={pair.newer === 'a'} />
        <FileSide f={pair.b} label="오른쪽" newest={pair.newer === 'b'} />
      </div>
      {comparing && <CompareView pair={pair} />}

      <div className="similar-actions">
        <div className="similar-action-group">
          <span className="muted">덮어쓰기(다른 쪽은 백업함으로)</span>
          <button type="button" disabled={busy} onClick={() => resolve.mutate({ action: 'overwrite', keep: 'a' })}>
            왼쪽만 남기기
          </button>
          <button type="button" disabled={busy} onClick={() => resolve.mutate({ action: 'overwrite', keep: 'b' })}>
            오른쪽만 남기기
          </button>
        </div>
        <div className="similar-action-group">
          <span className="muted">합치기(한 파일의 버전으로)</span>
          <select value={mergeKeep} onChange={(e) => setMergeKeep(e.target.value as 'a' | 'b')} aria-label="대표로 둘 파일">
            <option value="a">왼쪽을 대표로</option>
            <option value="b">오른쪽을 대표로</option>
          </select>
          <button type="button" disabled={busy} onClick={() => resolve.mutate({ action: 'merge', keep: mergeKeep })}>
            버전으로 묶기
          </button>
        </div>
        <div className="similar-action-group">
          {!renaming ? (
            <button type="button" disabled={busy} onClick={() => setRenaming(true)}>
              둘 다 남기기
            </button>
          ) : (
            <>
              <input
                aria-label="왼쪽 파일 이름"
                value={names.a}
                onChange={(e) => setNames((n) => ({ ...n, a: e.target.value }))}
              />
              <input
                aria-label="오른쪽 파일 이름"
                value={names.b}
                onChange={(e) => setNames((n) => ({ ...n, b: e.target.value }))}
              />
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() =>
                  resolve.mutate({
                    action: 'keep_both',
                    names: {
                      a: names.a !== pair.a.filename ? names.a : undefined,
                      b: names.b !== pair.b.filename ? names.b : undefined,
                    },
                  })
                }
              >
                이름 정하고 둘 다 남기기
              </button>
              <button type="button" className="link-button" onClick={() => setRenaming(false)}>
                취소
              </button>
            </>
          )}
        </div>
        <div className="similar-action-group">
          <span className="muted">잘못 묶였으면(파일은 그대로, 다시 묻지 않음)</span>
          <button type="button" disabled={busy} onClick={() => resolve.mutate({ action: 'not_similar' })}>
            비슷하지 않음
          </button>
        </div>
      </div>
      {resolve.error && <p className="status status-error">{resolve.error.message}</p>}
    </li>
  )
}

// '비슷하지 않음'으로 둔 쌍. 잘못 눌렀으면 다시 정리함에 올린다
function Dismissed() {
  const queryClient = useQueryClient()
  const dismissed = useQuery({ queryKey: ['similar-dismissed'], queryFn: getDismissedPairs })
  const reopen = useMutation({ mutationFn: reopenPair, onSuccess: () => refreshAll(queryClient) })
  if (!dismissed.data || dismissed.data.length === 0) return null
  return (
    <details className="similar-dismissed">
      <summary>비슷하지 않다고 한 쌍 {dismissed.data.length}개</summary>
      <ul className="card backup-list">
        {dismissed.data.map((p) => (
          <li key={p.id}>
            <div>
              {p.a.filename} · {p.b.filename}
              <div className="muted">{KIND_LABEL[p.kind](p.score)}</div>
            </div>
            <button type="button" disabled={reopen.isPending} onClick={() => reopen.mutate(p.id)}>
              다시 정리함에
            </button>
          </li>
        ))}
      </ul>
      {reopen.error && <p className="status status-error">{reopen.error.message}</p>}
    </details>
  )
}

function Backups() {
  const queryClient = useQueryClient()
  const backups = useQuery({ queryKey: ['similar-backups'], queryFn: getBackups })
  const restore = useMutation({
    mutationFn: restoreFile,
    onSuccess: () => refreshAll(queryClient),
  })
  if (backups.isPending) return <p className="placeholder">불러오는 중…</p>
  if (backups.error) return <p className="status status-error">{backups.error.message}</p>
  if (backups.data.length === 0) return <p className="placeholder">백업본이 없습니다.</p>
  return (
    <>
      <ul className="card backup-list">
      {backups.data.map((f) => (
        <li key={f.id}>
          <div>
            {f.has_content ? (
              <a href={fileContentUrl(f.id)} target="_blank" rel="noreferrer">
                {f.filename}
              </a>
            ) : (
              f.filename
            )}
            <div className="muted">
              {place(f)} · 백업 {when(f.superseded_at)}
            </div>
          </div>
          <span className="backup-actions">
            <button type="button" disabled={restore.isPending} onClick={() => restore.mutate(f.id)}>
              되살리기
            </button>
            {/* 12/6 박해용: 정리한 뒤 백업함에 남은 파일을 지울 길이 없었음 */}
            <DeleteFileButton file={{ id: f.id, filename: f.filename, version_count: 0 }} />
          </span>
        </li>
      ))}
      </ul>
      {restore.error && <p className="status status-error">{restore.error.message}</p>}
    </>
  )
}

// 정리할 쌍을 과목별로 묶어 보인다. courseId가 있으면 그 과목 파일이 낀 쌍만, focusId 쌍은 늘 보이고 강조한다
function PairGroups({ pairs, courseId, focusId }: { pairs: SimilarPair[]; courseId: string | null; focusId: string | null }) {
  const shown = courseId ? pairs.filter((p) => involvesCourse(p, courseId) || p.id === focusId) : pairs
  const groups = groupPairs(shown)
  // 과목 거르기 칸: 같은 과목 쌍이 있는 과목, 또는 쌍 한쪽이 그 과목인 과목(과목이 다른 쌍만 있는 과목도 거를 수 있게)
  const chips = new Map<string, string>()
  for (const p of pairs) {
    for (const f of [p.a, p.b]) if (f.course_id && f.course_name && !chips.has(f.course_id)) chips.set(f.course_id, f.course_name)
  }
  const courseName = courseId ? (chips.get(courseId) ?? null) : null
  const focusMissing = focusId !== null && !pairs.some((p) => p.id === focusId)

  // 판단 창에서 온 쌍으로 한 번만 스크롤하고 초점을 둔다(목록이 다시 그려져도 다시 움직이지 않게)
  const scrolled = useRef<string | null>(null)
  useEffect(() => {
    if (!focusId || scrolled.current === focusId) return
    const el = document.getElementById(`pair-${focusId}`)
    if (!el) return
    scrolled.current = focusId
    el.scrollIntoView({ block: 'center' })
    el.focus({ preventScroll: true })
  })

  return (
    <>
      {focusMissing && <p className="notice">그 쌍은 이미 정리했거나 지금 정리함에 없습니다.</p>}
      {chips.size > 1 || courseId ? (
        <nav className="similar-filter" aria-label="과목으로 거르기">
          {courseId ? (
            <Link to="/similar">전체 보기</Link>
          ) : (
            <span className="similar-filter-on" aria-current="true">
              전체
            </span>
          )}
          {[...chips.entries()]
            .sort((x, y) => x[1].localeCompare(y[1], 'ko'))
            .map(([id, name]) =>
              id === courseId ? (
                <span key={id} className="similar-filter-on" aria-current="true">
                  {name}
                </span>
              ) : (
                <Link key={id} to={courseLink(id)}>
                  {name}
                </Link>
              ),
            )}
        </nav>
      ) : null}
      {courseId && shown.length === 0 ? (
        <p className="placeholder">
          {courseName ? `${courseName}에` : '고른 과목에'} 정리할 유사 파일이 없습니다. <Link to="/similar">전체 보기</Link>
        </p>
      ) : (
        groups.map((g) => (
          <section key={g.key} className="similar-group" aria-label={g.title}>
            <h2 className="similar-group-title">
              {g.courseId ? <Link to={`/courses/${g.courseId}`}>{g.title}</Link> : g.title}
              {g.termName && <span className="muted"> · {g.termName}</span>}
              <span className="muted"> {g.pairs.length}쌍</span>
            </h2>
            <ul className="similar-list">
              {g.pairs.map((p) => (
                <PairCard key={p.id} pair={p} focused={p.id === focusId} />
              ))}
            </ul>
          </section>
        ))
      )}
    </>
  )
}

function SimilarPage() {
  const [tab, setTab] = useState<'pairs' | 'backups'>('pairs')
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar })
  const [params] = useSearchParams()
  const courseId = params.get('course') || null
  const focusId = params.get('pair') || null

  return (
    <div className="page">
      <h1>유사 파일 정리함</h1>
      <p className="lead">
        올릴 때는 묻지 않고 모두 저장했습니다. 내용이 같거나 판만 다른 파일을 모았으니 시간 날 때 정리하세요. 아무것도
        지우지 않습니다. 덮어쓴 파일은 백업함에 남고, 덮어쓴 파일과 묶은 버전 모두 대표로 고른 파일 아래(과목
        화면의 "옛 판")에서 언제든 되살릴 수 있습니다. 잘못 묶인 쌍은 "비슷하지 않음"을 누르면 다시 묻지 않습니다.
      </p>
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'pairs'} className={tab === 'pairs' ? 'active' : ''} onClick={() => setTab('pairs')}>
          정리할 쌍 {similar.data ? similar.data.pairs.length : ''}
        </button>
        <button type="button" role="tab" aria-selected={tab === 'backups'} className={tab === 'backups' ? 'active' : ''} onClick={() => setTab('backups')}>
          백업함 {similar.data ? similar.data.backup_count : ''}
        </button>
      </div>
      {tab === 'backups' ? (
        <Backups />
      ) : similar.isPending ? (
        <p className="placeholder">내 파일을 비교하는 중…</p>
      ) : similar.error ? (
        <p className="status status-error">{similar.error.message}</p>
      ) : similar.data.pairs.length === 0 ? (
        <p className="placeholder">{focusId ? '그 쌍은 이미 정리했습니다. ' : ''}정리할 유사 파일이 없습니다.</p>
      ) : (
        <PairGroups pairs={similar.data.pairs} courseId={courseId} focusId={focusId} />
      )}
      {tab === 'pairs' && <Dismissed />}
    </div>
  )
}

export default SimilarPage
