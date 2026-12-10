// AI 학습 도구(C안, 11/16). 메뉴 5개: 플래시 단어장 / 순서도·마인드맵 / 단권화 요약본 / 빈칸·예상문제(풀기·채점 포함) / 강의안-필기 교차분석.
// 과목과 주차 범위를 정하고 그 안의 자료(내가 올린 파일·eClass 제출물 본문·과제 설명) 중 고른 것만 Claude API로 보낸다.
// 만든 결과는 그 과목·주차의 산출물로 쌓인다(/artifacts/:id).
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { track } from '../analytics.ts'
import {
  generateArtifact,
  getAiSources,
  getAiStatus,
  getArtifacts,
  getTerms,
  type AiSource,
  type ToolKey,
} from '../api/client.ts'
import { AI_GENERATE_KEY, elapsedSeconds, useAiJobs, useTicker } from '../ai/jobs.ts'
import SourceBadge from '../components/SourceBadge.tsx'
import PricePlans from '../components/PricePlans.tsx'

type Menu = 'vocab' | 'visual' | 'summary' | 'quiz' | 'compare'

const MENUS: { key: Menu; label: string; desc: string; fits: string; output: string }[] = [
  { key: 'vocab', label: '플래시 단어장', desc: '자료에서 용어를 뽑아 카드로 만들고 퀴즈로 복습합니다.', fits: '암기할 용어가 많은 과목', output: '용어·뜻 카드, 4지선다 퀴즈' },
  { key: 'visual', label: '순서도·마인드맵', desc: '절차는 순서도로, 개념 관계는 마인드맵으로 정리합니다.', fits: '원리·흐름이 중요한 과목', output: '순서도 또는 마인드맵(고칠 수 있음)' },
  { key: 'summary', label: '시험 직전 요약본', desc: '고른 자료를 시험 직전에 읽을 요약본 하나로 묶습니다.', fits: '시험 직전 복습', output: '주제별 요약, 꼭 외울 용어, 인쇄' },
  { key: 'quiz', label: '빈칸·예상문제', desc: '빈칸 문제와 4지선다 예상문제를 만들고 그 자리에서 풀고 채점합니다.', fits: '문제 풀이 연습', output: '빈칸·예상문제, 채점, 해설' },
  { key: 'compare', label: '강의안-필기 교차분석', desc: '강의안과 내 필기를 맞대어 빠진 개념과 강조점을 찾습니다.', fits: '놓친 내용 점검', output: '빠진 개념, 강조점, 서로 다른 곳' },
]

const KIND_LABEL: Record<AiSource['kind'], string> = { upload: '내 자료', submission: 'eClass 제출물', assignment: '과제 설명' }

function SourceList({
  sources,
  picked,
  toggle,
  label,
}: {
  sources: AiSource[]
  picked: Set<string>
  toggle: (key: string) => void
  label: string
}) {
  if (sources.length === 0) return <p className="placeholder">이 범위에 넣을 수 있는 자료가 없습니다. 파일을 올리거나 범위를 넓혀 보세요.</p>
  return (
    <fieldset className="tool-sources">
      <legend>{label}</legend>
      {sources.map((s) => (
        <label key={s.key} className="check tool-source">
          <input type="checkbox" checked={picked.has(s.key)} onChange={() => toggle(s.key)} />
          <span>
            <strong>{s.title}</strong>
            <span className="muted">
              {' '}
              {s.week_no ? `${s.week_no}주` : '주차 모름'} · {KIND_LABEL[s.kind]}
              {s.kind === 'submission' && ` (${s.detail})`} · {s.chars.toLocaleString()}자
            </span>{' '}
            {s.kind === 'upload' ? <SourceBadge kind="user" /> : <SourceBadge kind="eclass" />}
          </span>
        </label>
      ))}
    </fieldset>
  )
}

function Maker({ menu }: { menu: Menu }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [params] = useSearchParams()
  const status = useQuery({ queryKey: ['ai-status'], queryFn: getAiStatus })
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  const [courseId, setCourseId] = useState(params.get('course') ?? '')
  // 올리기 판단 창의 '이 필기로 만들기'(11/19): 주소의 주차와 파일(source=file:<id>)을 미리 고른다
  const weekParam = Number(params.get('week'))
  const startWeek = Number.isInteger(weekParam) && weekParam >= 1 && weekParam <= 20 ? weekParam : null
  const [weekFrom, setWeekFrom] = useState<number | null>(startWeek)
  const [weekTo, setWeekTo] = useState<number | null>(startWeek)
  const [mode, setMode] = useState<'flowchart' | 'mindmap'>('flowchart')
  const [picked, setPicked] = useState<Set<string>>(() => {
    const source = params.get('source')
    return new Set(source && /^file:[\w-]+$/.test(source) ? [source] : [])
  })
  // 과목 화면 강의안 항목의 '강의안-필기 교차분석'(11/19 4번 묶음): 붙인 필기를 '내 필기' 쪽에 미리 고른다(notes=file:<id>)
  const [notes, setNotes] = useState<Set<string>>(() => {
    const note = params.get('notes')
    return new Set(menu === 'compare' && note && /^file:[\w-]+$/.test(note) ? [note] : [])
  })
  const [count, setCount] = useState<number | null>(null)
  const sources = useQuery({
    queryKey: ['ai-sources', courseId, weekFrom, weekTo],
    queryFn: () => getAiSources(courseId, weekFrom, weekTo),
    enabled: !!courseId,
  })
  const tool: ToolKey = menu === 'visual' ? mode : menu
  // 만드는 중에 다른 도구 탭으로 갔다 와도 '만드는 중'이 유지되고 두 번 누를 수 없다(검토)
  const busy = useIsMutating({ mutationKey: AI_GENERATE_KEY }) > 0
  // 경과 시간과 이 도구의 보통 소요 시간(서비스 전체 성공 호출의 중앙값, 11/19)
  const jobs = useAiJobs()
  const runningJob = jobs.filter((j) => j.status === 'pending').at(-1)
  const lastJob = jobs.at(-1)
  const now = useTicker(busy)
  // 실행 중인 작업의 도구 기준(다른 탭으로 옮겨도 그 작업의 보통 시간)
  const typical = status.data?.typical_seconds[runningJob?.tool ?? tool]
  const run = useMutation({
    mutationKey: AI_GENERATE_KEY,
    mutationFn: (toolKey: ToolKey) =>
      generateArtifact({
        tool: toolKey,
        course_id: courseId,
        week_from: weekFrom,
        week_to: weekTo,
        source_keys: [...picked],
        note_keys: menu === 'compare' ? [...notes] : [],
        count,
      }),
    onSuccess: (a) => {
      track('ai_generate', { tool: a.tool ?? menu }) // 만든 결과의 도구(만드는 중에 모양을 바꿔도 맞게)
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ['ai-status'] }),
        queryClient.invalidateQueries({ queryKey: ['artifacts'] }),
      ])
    },
    onError: () => void queryClient.invalidateQueries({ queryKey: ['ai-status'] }),
  })
  // 교차분석은 한 자료를 강의안과 내 필기에 함께 고를 수 없다(한쪽에서 고르면 다른 쪽에서 빠짐)
  const toggleIn =
    (set: Set<string>, update: (s: Set<string>) => void, other?: Set<string>, updateOther?: (s: Set<string>) => void) =>
    (key: string) => {
      const next = new Set(set)
      if (next.has(key)) next.delete(key)
      else {
        next.add(key)
        if (other?.has(key) && updateOther) {
          const o = new Set(other)
          o.delete(key)
          updateOther(o)
        }
      }
      update(next)
    }
  // 서버의 MAX_COUNT와 같게(ai_tools.py). 개수 칸은 단어장·빈칸·예상문제에만 있다
  const maxCount = menu === 'quiz' ? 20 : 40
  const inRange = (v: number | null, lo: number, hi: number) => v === null || (Number.isInteger(v) && v >= lo && v <= hi)
  const rangeOk =
    inRange(weekFrom, 1, 20) && inRange(weekTo, 1, 20) && (weekFrom === null || weekTo === null || weekFrom <= weekTo) && inRange(count, 1, maxCount)
  const all = sources.data ?? []
  const valid = new Set(all.map((s) => s.key))
  const chosen = [...picked].filter((k) => valid.has(k))
  const chosenNotes = [...notes].filter((k) => valid.has(k))
  const total = all.filter((s) => chosen.includes(s.key) || chosenNotes.includes(s.key)).reduce((n, s) => n + s.chars, 0)
  const st = status.data
  const max = st?.max_input_chars ?? 60000
  const over = total > max
  const ready =
    !!st?.enabled &&
    !st.blocked_reason &&
    !!courseId &&
    chosen.length > 0 &&
    (menu !== 'compare' || chosenNotes.length > 0) &&
    !over &&
    rangeOk
  const changeCourse = (id: string) => {
    setCourseId(id)
    setPicked(new Set())
    setNotes(new Set())
  }

  return (
    <section className="card tool-maker" aria-label="만들기">
      <h2>
        만들기 <SourceBadge kind="damoa" />
      </h2>
      {st && !st.enabled && (
        <p className="notice">AI가 아직 연결되지 않았습니다(서버에 Claude API 키가 없음). 키를 넣으면 바로 쓸 수 있습니다.</p>
      )}
      {st?.blocked_reason && <p className="notice">{st.blocked_reason}</p>}
      {/* 11/20 6번 묶음(후보 21): 하루 상한에 닿았을 때 요금 안내 시안(결제 없음) */}
      {st?.enabled && st.daily_limit > 0 && st.used_today >= st.daily_limit && <PricePlans where="ai_limit" />}
      <div className="form">
        <label>
          과목
          <select value={courseId} onChange={(e) => changeCourse(e.target.value)}>
            <option value="">과목을 고르세요</option>
            {terms.data?.terms.map((t) => (
              <optgroup key={t.id ?? 'none'} label={t.name}>
                {t.courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <div className="pf-form-row">
          <label>
            주차 범위(처음)
            <input type="number" min={1} max={20} value={weekFrom ?? ''} onChange={(e) => setWeekFrom(e.target.value ? Number(e.target.value) : null)} placeholder="전체" />
          </label>
          <label>
            주차 범위(끝)
            <input type="number" min={1} max={20} value={weekTo ?? ''} onChange={(e) => setWeekTo(e.target.value ? Number(e.target.value) : null)} placeholder="전체" />
          </label>
          {menu === 'visual' && (
            <label>
              모양
              <select value={mode} onChange={(e) => setMode(e.target.value as 'flowchart' | 'mindmap')}>
                <option value="flowchart">순서도</option>
                <option value="mindmap">마인드맵</option>
              </select>
            </label>
          )}
          {(menu === 'vocab' || menu === 'quiz') && (
            <label>
              {menu === 'vocab' ? '카드 수(안팎)' : '문제 수(종류마다)'}
              <input type="number" min={1} max={maxCount} value={count ?? ''} onChange={(e) => setCount(e.target.value ? Number(e.target.value) : null)} placeholder={menu === 'vocab' ? '20' : '5'} />
            </label>
          )}
        </div>
      </div>
      {courseId && sources.isPending && <p className="placeholder">자료 불러오는 중…</p>}
      {sources.error && <p className="status status-error">{sources.error.message}</p>}
      {sources.data &&
        (menu === 'compare' ? (
          <div className="tool-compare-cols">
            <SourceList sources={all} picked={picked} toggle={toggleIn(picked, setPicked, notes, setNotes)} label="강의안(기준, 내가 올린 강의 자료 등)" />
            <SourceList sources={all} picked={notes} toggle={toggleIn(notes, setNotes, picked, setPicked)} label="내 필기" />
          </div>
        ) : (
          <SourceList sources={all} picked={picked} toggle={toggleIn(picked, setPicked)} label={`넣을 자료 (${all.length})`} />
        ))}
      <p className={over ? 'status status-error' : 'muted'}>
        고른 자료 {total.toLocaleString()}자 / 한 번에 {max.toLocaleString()}자까지
        {over && ' · 자료를 덜 골라 주세요(자르지 않고 그대로 보냅니다)'}
      </p>
      {!rangeOk && (
        <p className="status status-error">주차는 1~20(처음이 끝보다 크지 않게), 개수는 1~{maxCount}로 적어 주세요.</p>
      )}
      <p className="muted tool-privacy">
        고른 자료의 본문과 자료 이름, 과목 이름, 이 범위의 eClass 주차 항목 이름이 Claude API(Anthropic)로 보내집니다. 다모아에는
        결과만 저장하고, Anthropic은 상용 약관상 이 자료로 모델을 학습하지 않습니다.
      </p>
      {/* 이 화면이 다시 그려지면(다른 탭에 갔다 옴) 이전 실패를 모르므로, 마지막 작업이 실패였으면 그 이유를 보인다 */}
      {(run.error ?? (lastJob?.status === 'error' && !busy ? lastJob.error : null)) && (
        <p className="status status-error">{(run.error ?? lastJob?.error)?.message}</p>
      )}
      <div className="pf-form-actions">
        <button
          type="button"
          className="primary"
          disabled={!ready || busy}
          onClick={() => run.mutate(tool, { onSuccess: (a) => navigate(`/artifacts/${a.id}`) })}
        >
          {busy
            ? `만드는 중… ${elapsedSeconds(runningJob, now)}초${typical ? ` · 보통 ${typical}초` : ''}`
            : '만들기'}
        </button>
        {st && (
          <span className="muted">
            AI 호출 1회 · 오늘 {st.used_today}/{st.daily_limit}회 · 이번 달 서비스 전체 ${st.spent_month_usd.toFixed(2)} / $
            {st.monthly_budget_usd.toFixed(0)}
            {st.demo_reserve_usd > 0 &&
              ` (그중 $${st.demo_reserve_usd.toFixed(0)}는 시연 몫이라 $${st.budget_for_user_usd.toFixed(0)}까지 씁니다)`}
          </span>
        )}
      </div>
    </section>
  )
}

function Recent({ tools }: { tools: ToolKey[] }) {
  const items = useQuery({ queryKey: ['artifacts', 'all'], queryFn: () => getArtifacts() })
  const mine = (items.data ?? []).filter((a) => a.tool && tools.includes(a.tool)).slice(0, 10)
  return (
    <section className="card" aria-label="최근 만든 것">
      <h2>최근 만든 것</h2>
      {items.isPending && <p className="placeholder">불러오는 중…</p>}
      {items.data && mine.length === 0 && <p className="placeholder">아직 없습니다.</p>}
      <ul className="file-list plain">
        {mine.map((a) => (
          <li key={a.id}>
            <Link to={`/artifacts/${a.id}`}>{a.title}</Link>{' '}
            <span className="muted">
              {a.course_name}
              {a.week_no ? ` · ${a.week_no}주차` : ''} · {new Date(a.created_at).toLocaleDateString('ko-KR')}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

function ToolPage() {
  const { tool = 'vocab' } = useParams()
  const [params] = useSearchParams()
  const menu = (MENUS.find((m) => m.key === tool) ?? MENUS[0]).key
  const info = MENUS.find((m) => m.key === menu)!
  const tools: ToolKey[] = menu === 'visual' ? ['flowchart', 'mindmap'] : [menu]
  return (
    <div className="page">
      <nav className="tabs tool-tabs" aria-label="AI 학습 도구">
        {MENUS.map((m) => (
          <Link key={m.key} to={`/tools/${m.key}`} className={m.key === menu ? 'active' : ''} aria-current={m.key === menu ? 'page' : undefined}>
            {m.label}
          </Link>
        ))}
      </nav>
      <h1>
        {info.label} <span className="src src-damoa">AI</span>
      </h1>
      <p className="lead">{info.desc}</p>
      <p className="muted">
        잘 맞는 경우: {info.fits} · 결과: {info.output}
      </p>
      <div className="tool-layout">
        {/* 주소의 과목·주차·파일·필기가 바뀌면('이 필기로 만들기', 강의안 항목의 교차분석) 다시 그려 미리 고른다 */}
        <Maker
          key={`${menu}?${params.get('course') ?? ''}|${params.get('week') ?? ''}|${params.get('source') ?? ''}|${params.get('notes') ?? ''}`}
          menu={menu}
        />
        <Recent tools={tools} />
      </div>
    </div>
  )
}

export default ToolPage
