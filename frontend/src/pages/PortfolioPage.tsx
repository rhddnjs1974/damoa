// 포트폴리오(C안, 11/16). 프로젝트·대외활동 / 수상·자격·어학 / 공개 프로필 세 탭.
// 공개 프로필에는 '공개'로 표시한 프로젝트·항목만 나온다(11/16 결정). 과목·점수·파일·이메일은 나오지 않는다.
// 11/19: 맨 위 프로필 카드(후보 22), '수상' 칸은 사진 갤러리이고 새 수상은 사진 필수(결정 7, 사진은 내 화면에서만).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  createProfileItem,
  createProject,
  deleteProfileItem,
  getConfig,
  getProfileItems,
  getProjects,
  getPublicSettings,
  getTemplates,
  getTerms,
  patchProfileItem,
  patchProject,
  savePublicSettings,
  unlinkEvidence,
  uploadEvidence,
  fileContentUrl,
  type Me,
  type ProfileItem,
  type ProfileItemInput,
  type ProfileItemKind,
  type ProjectSummary,
} from '../api/client.ts'
import AwardGallery, { PhotoPreview } from '../components/AwardGallery.tsx'
import ExpiryAlerts from '../components/ExpiryAlerts.tsx'
import ProfileCard from '../components/ProfileCard.tsx'
import SourceBadge from '../components/SourceBadge.tsx'
import { PHOTO_ACCEPT, photoProblem, sendPhoto } from '../portfolio/photo.ts'
import { usePending } from '../ui/pending.ts'
import DraftSwitch from '../drafts/DraftSwitch.tsx'
import { useDraft } from '../drafts/drafts.ts'
import ProjectDrafts from '../drafts/ProjectDrafts.tsx'
import PublicProfileDraft from '../drafts/PublicProfileDraft.tsx'

const STATUS_LABEL: Record<string, string> = { PLANNED: '계획', IN_PROGRESS: '진행 중', COMPLETED: '완료', ARCHIVED: '보관' }

function dateRange(start: string | null, end: string | null): string {
  const f = (d: string) => d.replaceAll('-', '.')
  if (start && end) return `${f(start)} ~ ${f(end)}`
  if (start) return `${f(start)} ~`
  if (end) return `~ ${f(end)}`
  return '기간 미정'
}

// ---------------- 프로젝트 ----------------

function NewProject({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const templates = useQuery({ queryKey: ['templates'], queryFn: getTemplates })
  const terms = useQuery({ queryKey: ['terms'], queryFn: getTerms })
  const [picked, setPicked] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [courseId, setCourseId] = useState('')
  const create = useMutation({
    // 포트폴리오 화면에서 만들면 종류와 상관없이 포트폴리오에 넣는다(12/8)
    mutationFn: () => createProject({ template_key: picked ?? '', title, related_course_id: courseId || null, in_portfolio: true }),
    onSuccess: async (p) => {
      await queryClient.invalidateQueries({ queryKey: ['projects'] })
      navigate(`/portfolio/projects/${p.id}`)
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (picked && title.trim()) create.mutate()
  }
  return (
    <section className="card" aria-label="새 프로젝트">
      <div className="pf-head">
        <h2>
          새 프로젝트 <SourceBadge kind="damoa" />
        </h2>
        <button type="button" className="link-button" onClick={onClose}>
          닫기
        </button>
      </div>
      <p className="muted">템플릿을 고르면 쓸 항목이 정해집니다. 과목을 연결하면 그 과목에 낸 과제 파일을 산출물로 가져올 수 있습니다.</p>
      <div className="pf-templates" role="radiogroup" aria-label="템플릿">
        {templates.data?.map((t) => (
          <button
            key={t.key}
            type="button"
            role="radio"
            aria-checked={picked === t.key}
            className={`pf-template${picked === t.key ? ' active' : ''}`}
            onClick={() => setPicked(t.key)}
          >
            <strong>{t.name}</strong>
            <span className="muted">{t.description}</span>
            <span className="pf-template-secs">{t.sections.join(' · ')}</span>
          </button>
        ))}
      </div>
      {picked && (
        <form className="form pf-new-form" onSubmit={submit}>
          <label>
            제목
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={255} required placeholder="예: 캡스톤 다모아" />
          </label>
          <label>
            연결할 과목(선택)
            <select value={courseId} onChange={(e) => setCourseId(e.target.value)}>
              <option value="">연결하지 않음</option>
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
          {create.error && <p className="status status-error">{create.error.message}</p>}
          <button type="submit" className="primary" disabled={create.isPending || !title.trim()}>
            이 템플릿으로 만들기
          </button>
        </form>
      )}
    </section>
  )
}

function ProjectCard({ p }: { p: ProjectSummary }) {
  const pct = p.progress_total ? Math.round((p.progress_done / p.progress_total) * 100) : 0
  return (
    <li className="pf-card">
      <div className="pf-card-top">
        <span className="pill">{p.kind_label}</span>
        <span className="muted">{STATUS_LABEL[p.status] ?? p.status}</span>
        <span className="muted">{p.scope_label}</span>
        {p.is_public && <span className="badge badge-ok">공개</span>}
      </div>
      <Link to={`/portfolio/projects/${p.id}`} className="pf-card-title">
        {p.title}
      </Link>
      <div className="muted pf-card-meta">
        {p.related_course && (
          <span>
            {p.related_course.name} 연결 <SourceBadge kind="eclass" />
          </span>
        )}
        <span>{dateRange(p.start_date, p.end_date)}</span>
        {/* 12/6 박해용 '포트폴리오에서 프로젝트 자료를 볼 수 없음': 자료는 프로젝트 화면에 있어 바로 가는 길을 둔다 */}
        <Link to={`/courses/${p.course_id}`}>자료 보기</Link>
      </div>
      <div className="pf-progress" aria-label={`템플릿 ${p.progress_total}개 중 ${p.progress_done}개 작성`}>
        <div className="bar">
          <i style={{ width: `${pct}%` }} />
        </div>
        <span className="muted">
          템플릿 {p.progress_total}개 중 {p.progress_done}개 작성
        </span>
      </div>
    </li>
  )
}

function ProjectsTab() {
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects })
  const [creating, setCreating] = useState(false)
  // 회의 시안(11/21 8번 묶음): 팀원이 시안 보기를 켰을 때만 'now' 밖의 값이 온다. 'now'면 지금 화면 그대로
  const view = useDraft('projects')
  // 12/8 통화: 포트폴리오에는 '포트폴리오에 넣기'를 체크한 프로젝트만(개인 공부·동아리 같은 예전 모음은 체크해야 들어옴)
  const mine = projects.data?.filter((p) => p.in_portfolio !== false)
  const left = (projects.data?.length ?? 0) - (mine?.length ?? 0)
  return (
    <>
      <DraftSwitch draftKey="projects" />
      <div className="pf-head">
        <p className="muted">
          수업·동아리·대외활동·공모전을 템플릿으로 정리합니다. 프로젝트마다 자료를 모으는 과목 화면이 있고, 칸반·기간 타임라인은{' '}
          <Link to="/projects">프로젝트 모아 보기</Link>에 있습니다. <SourceBadge kind="user" />
        </p>
        {!creating && (
          <button type="button" className="primary" onClick={() => setCreating(true)}>
            새 프로젝트
          </button>
        )}
      </div>
      {creating && <NewProject onClose={() => setCreating(false)} />}
      {projects.isPending && <p className="placeholder">불러오는 중…</p>}
      {projects.error && <p className="status status-error">{projects.error.message}</p>}
      {mine?.length === 0 && !creating && <p className="placeholder">포트폴리오에 넣은 프로젝트가 없습니다. '새 프로젝트'로 시작하세요.</p>}
      {left > 0 && (
        <p className="muted">
          포트폴리오에 넣지 않은 프로젝트 {left}개는 <Link to="/projects">프로젝트 모아 보기</Link>에 있습니다. 넣으려면 그 프로젝트 화면에서
          '포트폴리오에 넣기'를 체크합니다.
        </p>
      )}
      {mine && mine.length > 0 && view !== 'now' && <ProjectDrafts view={view} projects={mine} />}
      {mine && mine.length > 0 && view === 'now' && (
        <ul className="pf-grid">
          {mine.map((p) => (
            <ProjectCard key={p.id} p={p} />
          ))}
        </ul>
      )}
    </>
  )
}

// ---------------- 수상·자격·어학 ----------------

// 수상과 자격·어학을 나눠 보인다(공개 프로필과 같은 구분, 11/19). 자격·어학 칸의 등록 창에서만 종류를 고른다
type ItemGroup = 'award' | 'cert'
const GROUPS: { key: ItemGroup; title: string; empty: string }[] = [
  { key: 'award', title: '수상', empty: '아직 등록한 수상이 없습니다.' },
  { key: 'cert', title: '자격·어학', empty: '아직 등록한 자격증·어학 성적이 없습니다.' },
]

const CERT_KIND_OPTIONS: { value: ProfileItemKind; label: string }[] = [
  { value: 'CERTIFICATION', label: '자격증' },
  { value: 'LANGUAGE_SCORE', label: '어학' },
]

function groupOf(item: Pick<ProfileItem, 'kind'>): ItemGroup {
  return item.kind === 'AWARD' ? 'award' : 'cert'
}

// 자격·어학 순서: 아직 유효한 것은 만료가 가까운 순, 그다음 이미 만료된 것(최근에 만료된 순), 만료일이 없는 것은 맨 뒤.
// 수상은 서버 순서(수상일 최근 순) 그대로.
function byExpiry(a: ProfileItem, b: ProfileItem): number {
  const rank = (i: ProfileItem) => (!i.expires_on ? 2 : i.expiry_state === 'expired' ? 1 : 0)
  const ra = rank(a)
  const rb = rank(b)
  if (ra !== rb) return ra - rb
  if (ra === 2 || !a.expires_on || !b.expires_on) return 0
  return ra === 0 ? a.expires_on.localeCompare(b.expires_on) : b.expires_on.localeCompare(a.expires_on)
}

const EVIDENCE_MAX = 20 * 1024 * 1024

function plusTwoYears(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  const day = m === 2 && d === 29 ? 28 : d
  return `${y + 2}-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

function dday(item: Pick<ProfileItem, 'days_left' | 'expiry_state' | 'kind'>): { text: string; tone: string } {
  if (item.expiry_state === 'none') return { text: item.kind === 'AWARD' ? '만료 없음' : '유효기간 없음', tone: 'muted' }
  if (item.expiry_state === 'expired') return { text: '만료됨', tone: 'expired' }
  const left = item.days_left ?? 0
  return { text: left === 0 ? 'D-DAY' : `D-${left}`, tone: item.expiry_state === 'ok' ? 'ok' : 'soon' }
}

function ItemForm({ me, group, label, onDone }: { me: Me; group: ItemGroup; label: string; onDone: () => void }) {
  const queryClient = useQueryClient()
  const empty: ProfileItemInput = {
    kind: group === 'award' ? 'AWARD' : 'CERTIFICATION',
    title: '',
    issuer: null,
    acquired_on: null,
    expires_on: null,
    score: null,
    notify: true,
    is_public: false,
  }
  const [v, setV] = useState<ProfileItemInput>(empty)
  const [autoExpiry, setAutoExpiry] = useState(true)
  const [file, setFile] = useState<File | null>(null)
  // 수상 사진(11/19 결정 7: 새 수상은 사진 필수). 올린 사진 id는 같은 사진으로 다시 저장할 때(예: 409 뒤) 다시 올리지 않으려고 둔다
  const needsPhoto = group === 'award'
  const [photo, setPhoto] = useState<File | null>(null)
  const [photoProblemText, setPhotoProblemText] = useState<string | null>(null)
  const uploaded = useRef<{ file: File; id: string } | null>(null)
  const set = (patch: Partial<ProfileItemInput>) => setV((old) => ({ ...old, ...patch }))
  // 어학 성적은 응시일 + 2년을 만료일로 채운다(고치면 자동 채우기를 멈춤)
  const setAcquired = (d: string) => {
    set({ acquired_on: d || null, ...(v.kind === 'LANGUAGE_SCORE' && autoExpiry ? { expires_on: d ? plusTwoYears(d) : null } : {}) })
  }
  const save = useMutation({
    mutationFn: async () => {
      if (file && file.size > EVIDENCE_MAX) throw new Error('증빙 파일은 20MB까지 올릴 수 있습니다')
      let photoId: string | null = null
      if (needsPhoto) {
        if (!photo) throw new Error('수상 사진을 골라 주세요')
        if (uploaded.current?.file !== photo) uploaded.current = { file: photo, id: (await sendPhoto(queryClient, photo, me.id)).id }
        photoId = uploaded.current.id
      }
      const item = await createProfileItem({ ...v, title: v.title.trim(), ...(photoId ? { photo_file_id: photoId } : {}) })
      if (file) {
        if (file.size > EVIDENCE_MAX) throw new Error('증빙 파일은 20MB까지 올릴 수 있습니다')
        // 서버 설정을 꼭 받은 뒤 방식을 정한다(11/15 업로드 버그와 같은 실수를 피함)
        const config = await queryClient.ensureQueryData({ queryKey: ['config'], queryFn: getConfig, staleTime: Infinity })
        await uploadEvidence(item.id, file, config.upload_mode === 'blob' ? 'blob' : 'direct', me.id)
      }
      return item
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['profile-items'] })
      await queryClient.invalidateQueries({ queryKey: ['public-settings'] })
      setV(empty)
      setFile(null)
      setPhoto(null)
      uploaded.current = null
      onDone()
    },
  })
  return (
    <form
      className="card form pf-item-form"
      aria-label={label}
      onSubmit={(e) => {
        e.preventDefault()
        if (v.title.trim() && (!needsPhoto || photo)) save.mutate()
      }}
    >
      <div className="pf-form-row">
        {group === 'cert' && (
          <label>
            종류
            <select
              value={v.kind}
              onChange={(e) => {
                const kind = e.target.value as ProfileItemKind
                const wasAuto = v.kind === 'LANGUAGE_SCORE' && autoExpiry
                let expires = v.expires_on
                if (kind === 'LANGUAGE_SCORE') expires = autoExpiry || !v.expires_on ? (v.acquired_on ? plusTwoYears(v.acquired_on) : null) : v.expires_on
                else if (wasAuto) expires = null
                set({ kind, score: kind === 'LANGUAGE_SCORE' ? v.score : null, expires_on: expires })
                if (kind === 'LANGUAGE_SCORE' && !v.expires_on) setAutoExpiry(true)
              }}
            >
              {CERT_KIND_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          이름
          <input
            value={v.title}
            onChange={(e) => set({ title: e.target.value })}
            required
            maxLength={255}
            placeholder={group === 'award' ? '예: 캡스톤디자인 경진대회 우수상' : '예: 정보처리기사, TOEIC'}
          />
        </label>
        <label>
          발급·주최 기관
          <input value={v.issuer ?? ''} onChange={(e) => set({ issuer: e.target.value || null })} maxLength={255} />
        </label>
      </div>
      <div className="pf-form-row">
        <label>
          {v.kind === 'AWARD' ? '수상일' : v.kind === 'LANGUAGE_SCORE' ? '응시일' : '취득일'}
          <input type="date" value={v.acquired_on ?? ''} onChange={(e) => setAcquired(e.target.value)} />
        </label>
        {v.kind === 'LANGUAGE_SCORE' && (
          <label>
            점수·등급
            <input value={v.score ?? ''} onChange={(e) => set({ score: e.target.value || null })} maxLength={50} placeholder="예: 900, IH" />
          </label>
        )}
        {v.kind !== 'AWARD' && (
          <label>
            만료일
            <input
              type="date"
              value={v.expires_on ?? ''}
              onChange={(e) => {
                setAutoExpiry(false)
                set({ expires_on: e.target.value || null })
              }}
            />
            {v.kind === 'LANGUAGE_SCORE' && autoExpiry && v.expires_on && (
              <span className="hint">
                어학 성적 유효기간 2년으로 채웠습니다(고칠 수 있음) <SourceBadge kind="damoa" />
              </span>
            )}
          </label>
        )}
      </div>
      {needsPhoto && (
        <div className="pf-form-row pf-photo-pick">
          <label>
            수상 사진(필수, 내 화면에만 보임)
            <input
              type="file"
              accept={PHOTO_ACCEPT}
              onChange={(e) => {
                const f = e.target.files?.[0] ?? null
                const why = f ? photoProblem(f) : null
                setPhotoProblemText(why)
                setPhoto(why ? null : f)
                if (why) e.target.value = ''
              }}
            />
            <span className="hint">
              JPG·PNG·WebP. 긴 변 1600px로 줄이고 위치 등 촬영 정보를 지운 뒤 올립니다. 공개 프로필에는 나오지 않습니다.
            </span>
          </label>
          {photo && <PhotoPreview file={photo} alt="고른 수상 사진 미리 보기" />}
          {photoProblemText && <p className="status status-error">{photoProblemText}</p>}
        </div>
      )}
      <div className="pf-form-row pf-checks">
        {v.kind !== 'AWARD' && (
          <label className="check">
            <input type="checkbox" checked={v.notify} onChange={(e) => set({ notify: e.target.checked })} /> 만료 30일 전부터 다모아 화면에 알림
          </label>
        )}
        <label className="check">
          <input type="checkbox" checked={v.is_public} onChange={(e) => set({ is_public: e.target.checked })} /> 공개 프로필에 보이기
        </label>
        <label>
          증빙 파일(선택, 공개되지 않음)
          <input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
      <div className="pf-form-actions">
        <button type="submit" className="primary" disabled={save.isPending || !v.title.trim() || (needsPhoto && !photo)}>
          {save.isPending ? '저장 중…' : '저장'}
        </button>
        <button type="button" onClick={onDone}>
          취소
        </button>
      </div>
    </form>
  )
}

function ItemRow({ item, me }: { item: ProfileItem; me: Me }) {
  const queryClient = useQueryClient()
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['profile-items'] }),
      queryClient.invalidateQueries({ queryKey: ['public-settings'] }),
    ])
  const pending = usePending<boolean>()
  const toggle = useMutation({
    mutationFn: (pub: boolean) => patchProfileItem(item.id, { is_public: pub }),
    onSuccess: refresh,
    onSettled: () => pending.settle('pub'),
  })
  const remove = useMutation({ mutationFn: () => deleteProfileItem(item.id), onSuccess: refresh })
  const unlink = useMutation({ mutationFn: () => unlinkEvidence(item.id), onSuccess: refresh })
  const notify = useMutation({
    mutationFn: (on: boolean) => patchProfileItem(item.id, { notify: on }),
    onSuccess: refresh,
    onSettled: () => pending.settle('notify'),
  })
  const attach = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > EVIDENCE_MAX) throw new Error('증빙 파일은 20MB까지 올릴 수 있습니다')
      const config = await queryClient.ensureQueryData({ queryKey: ['config'], queryFn: getConfig, staleTime: Infinity })
      return uploadEvidence(item.id, file, config.upload_mode === 'blob' ? 'blob' : 'direct', me.id)
    },
    onSuccess: refresh,
  })
  const d = dday(item)
  return (
    <li className="pf-item">
      <div className="pf-item-main">
        <span className="pill">{item.kind_label}</span>
        <strong>
          {item.title}
          {item.score && ` ${item.score}`}
        </strong>
        <span className="muted">
          {[item.issuer, item.acquired_on?.replaceAll('-', '.')].filter(Boolean).join(' · ')}
        </span>
        {item.evidence && (
          <span className="muted">
            증빙{' '}
            {item.evidence.has_content ? (
              <a href={fileContentUrl(item.evidence.id)} target="_blank" rel="noreferrer">
                {item.evidence.filename}
              </a>
            ) : (
              item.evidence.filename
            )}{' '}
            <button
              type="button"
              className="link-button"
              aria-label={`${item.title} 증빙 빼기`}
              disabled={unlink.isPending}
              onClick={() => unlink.mutate()}
            >
              빼기
            </button>
          </span>
        )}
        {!item.evidence && (
          <label className="link-button pf-attach">
            {attach.isPending ? '올리는 중…' : '증빙 올리기'}
            <input
              type="file"
              className="sr-only"
              aria-label={`${item.title} 증빙 올리기`}
              disabled={attach.isPending}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) attach.mutate(f)
                e.target.value = ''
              }}
            />
          </label>
        )}
        {attach.error && <span className="status status-error">{attach.error.message}</span>}
      </div>
      <div className="pf-item-side">
        {item.expires_on && <span className="muted">{item.expires_on.replaceAll('-', '.')} 만료</span>}
        <span className={`dday dday-${d.tone}`}>{d.text}</span>
        {item.expires_on && (
          <label className="check">
            <input
              type="checkbox"
              aria-label={`${item.title} 만료 알림`}
              checked={pending.get('notify', item.notify)}
              disabled={notify.isPending}
              onChange={(e) => {
                pending.set('notify', e.target.checked)
                notify.mutate(e.target.checked)
              }}
            />{' '}
            알림
          </label>
        )}
        <label className="check">
          <input
            type="checkbox"
            aria-label={`${item.title} 공개`}
            checked={pending.get('pub', item.is_public)}
            disabled={toggle.isPending}
            onChange={(e) => {
              pending.set('pub', e.target.checked)
              toggle.mutate(e.target.checked)
            }}
          />{' '}
          공개
        </label>
        <button
          type="button"
          className="link-button"
          aria-label={`${item.title} 지우기`}
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(`'${item.title}'을(를) 지울까요? 증빙 파일은 남습니다.`)) remove.mutate()
          }}
        >
          지우기
        </button>
      </div>
    </li>
  )
}

function AwardsTab({ me }: { me: Me }) {
  const items = useQuery({ queryKey: ['profile-items'], queryFn: getProfileItems })
  // 등록 창은 한 번에 하나만 연다
  const [open, setOpen] = useState<ItemGroup | null>(null)
  return (
    <>
      {items.data && <ExpiryAlerts items={items.data} />}
      {items.isPending && <p className="placeholder">불러오는 중…</p>}
      {items.error && <p className="status status-error">{items.error.message}</p>}
      {items.data &&
        GROUPS.map((g) => {
          const rows = items.data.filter((i) => groupOf(i) === g.key)
          if (g.key === 'cert') rows.sort(byExpiry)
          const label = `${g.title} 등록`
          return (
            <section key={g.key} className="pf-group" aria-label={g.title}>
              <div className="pf-head">
                <h2>
                  {g.title} <span className="muted">{rows.length}</span> <SourceBadge kind="user" />
                </h2>
                {open !== g.key && (
                  <button type="button" className="primary" aria-label={label} onClick={() => setOpen(g.key)}>
                    등록
                  </button>
                )}
              </div>
              {g.key === 'cert' && rows.length > 1 && (
                <p className="muted pf-group-hint">만료가 가까운 것부터, 이미 만료된 것, 만료일이 없는 것 순입니다.</p>
              )}
              {open === g.key && <ItemForm me={me} group={g.key} label={label} onDone={() => setOpen(null)} />}
              {rows.length === 0 && open !== g.key && <p className="placeholder">{g.empty}</p>}
              {rows.length > 0 && g.key === 'award' && <AwardGallery items={rows} me={me} />}
              {rows.length > 0 && g.key === 'cert' && (
                <ul className="card pf-items">
                  {rows.map((i) => (
                    <ItemRow key={i.id} item={i} me={me} />
                  ))}
                </ul>
              )}
            </section>
          )
        })}
    </>
  )
}

// ---------------- 공개 프로필 ----------------

// 저장에 성공한 뒤 초안에서 보낸 값과 지금 값이 같은 칸만 뺀다. 남는 칸이 없으면 null(11/20 재검토 7번)
function dropSentFields<T extends object>(draft: Partial<T> | null, sent: Partial<T>): Partial<T> | null {
  if (!draft) return draft
  const next: Partial<T> = { ...draft }
  for (const key of Object.keys(sent) as (keyof T)[]) {
    if (key in next && next[key] === sent[key]) delete next[key]
  }
  return Object.keys(next).length > 0 ? next : null
}

function ProfileTab() {
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ['public-settings'], queryFn: getPublicSettings })
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects })
  const items = useQuery({ queryKey: ['profile-items'], queryFn: getProfileItems })
  type Values = { slug: string; headline: string; public_name: string; affiliation: string }
  // 초안에는 사용자가 고친 칸만 담는다. 고치지 않은 칸은 늘 서버의 지금 값을 보이고 보내지 않는다
  // (카드에서 한 줄 소개를 바꾼 뒤 여기서 학교만 고쳐 저장해도 옛 소개로 되돌리지 않게, 11/19 검토 10)
  const [draft, setDraft] = useState<Partial<Values> | null>(null)
  const [copied, setCopied] = useState(false)
  const [suggestion, setSuggestion] = useState<string | null>(null)
  const s = settings.data
  if (s && !s.slug && suggestion === null) setSuggestion(s.suggested_slug)
  const saved: Values = {
    slug: s?.slug ?? suggestion ?? s?.suggested_slug ?? '',
    headline: s?.headline ?? '',
    public_name: s?.public_name ?? '',
    affiliation: s?.affiliation ?? '',
  }
  const form: Values = { ...saved, ...draft }
  const pending = usePending<boolean>()
  const save = useMutation({
    mutationFn: (p: { enabled: boolean; slug: string; changed: Partial<Values>; fromForm: boolean }) => {
      const body: Parameters<typeof savePublicSettings>[0] = { slug: p.slug, is_enabled: p.enabled }
      for (const key of ['headline', 'public_name', 'affiliation'] as const) {
        if (key in p.changed) body[key] = p.changed[key] || null
      }
      return savePublicSettings(body) // 서버는 보낸 칸만 고친다
    },
    onSuccess: (data, p) => {
      queryClient.setQueryData(['public-settings'], data)
      void queryClient.invalidateQueries({ queryKey: ['profile-card'] }) // 이름·한 줄 소개·공개 여부가 카드에도 보인다
      // 초안을 통째로 지우지 않고, 보낸 칸 중 요청이 오가는 사이 더 고치지 않은 칸만 뺀다(11/20 재검토 7번).
      // 저장 중에도 입력 칸은 열려 있어 그사이 적은 값이 사라지지 않게 한다. 실패하면 초안은 그대로 둔다
      if (p.fromForm) setDraft((d) => dropSentFields(d, p.changed))
    },
    onSettled: () => pending.settle('enabled'),
  })
  const toggleProject = useMutation({
    mutationFn: (p: { id: string; pub: boolean }) => patchProject(p.id, { is_public: p.pub }),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['public-settings'] }),
      ]),
    onSettled: (_d, _e, p) => pending.settle(`project:${p.id}`),
  })
  const toggleItem = useMutation({
    mutationFn: (p: { id: string; pub: boolean }) => patchProfileItem(p.id, { is_public: p.pub }),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['profile-items'] }),
        queryClient.invalidateQueries({ queryKey: ['public-settings'] }),
      ]),
    onSettled: (_d, _e, p) => pending.settle(`item:${p.id}`),
  })
  if (settings.isPending) return <p className="placeholder">불러오는 중…</p>
  if (settings.error || !s) return <p className="status status-error">{settings.error?.message}</p>
  const url = s.slug ? `${window.location.origin}/p/${s.slug}` : null
  const edit = (patch: Partial<Values>) => setDraft((d) => ({ ...d, ...patch }))
  // 켜면 쓰일 값: 고치던 칸이 있으면 그 값, 없으면 저장된 값(11/19 검토 8). 켜기 전에 이름·주소를 미리 보여 준다
  const nextName = form.public_name.trim()

  return (
    <>
      <DraftSwitch draftKey="public-profile" />
      <p className="muted">
        공개 화면에는 맨 위 프로필 카드의 희망 직무·한 줄 소개·기술 태그와 '공개'로 표시한 프로젝트·수상·자격이 나옵니다. 과목·점수·제출
        파일·수상 사진·이메일은 나오지 않습니다. <SourceBadge kind="damoa" />
      </p>
      <section className="card" aria-label="공개 링크">
        <div className="pf-head">
          <h2>공개 링크</h2>
          <label className="switch">
            <input
              type="checkbox"
              role="switch"
              aria-label="공개 링크"
              checked={pending.get('enabled', s.is_enabled)}
              disabled={save.isPending}
              onChange={(e) => {
                const on = e.target.checked
                pending.set('enabled', on)
                // 켤 때 고치던 칸이 있으면 그 값으로 저장하고, 성공하면 보낸 칸을 초안에서 뺀다(11/20 재검토 7번). 카드 저장이 무작위 주소로 설정을 먼저 만들었어도
                // 입력한 주소·공개 이름이 쓰인다(11/19 검토 8). 끌 때는 고치던 칸을 저장하지 않는다(서버도 끄기만 한다)
                if (on && draft) save.mutate({ enabled: true, slug: form.slug, changed: draft, fromForm: true })
                else save.mutate({ enabled: on, slug: saved.slug, changed: {}, fromForm: false })
              }}
            />{' '}
            {s.is_enabled ? '켜짐' : '꺼짐'}
          </label>
        </div>
        {s.is_enabled && url ? (
          <p className="pf-url">
            <a href={url} target="_blank" rel="noreferrer">
              {url}
            </a>{' '}
            <button
              type="button"
              onClick={() => {
                void navigator.clipboard?.writeText(url).then(() => setCopied(true))
              }}
            >
              {copied ? '복사됨' : '복사'}
            </button>
          </p>
        ) : (
          <>
            <p className="muted">링크가 꺼져 있습니다. 켜기 전에는 아무도 이 프로필을 볼 수 없습니다.</p>
            <p className={nextName ? 'muted' : 'status status-warn'}>
              켜면 이름 <strong>{nextName || s.default_name}</strong>
              {nextName ? '' : '(가입 이름)'}, 주소 /p/{form.slug}로 공개됩니다.
              {!nextName && " 공개 이름이 비어 있어 가입 이름이 그대로 나갑니다. 실명을 내지 않으려면 아래 '공개 이름'을 먼저 적어 주세요."}
            </p>
          </>
        )}
        <p className="muted">
          공개 화면에 나오는 것: 프로필 카드(희망 직무·한 줄 소개·기술 태그) · 공개 프로젝트 {s.public_projects}개 · 공개 수상·자격{' '}
          {s.public_items}개. 비공개 {s.hidden}개는 나오지 않습니다
        </p>
        <form
          className="form pf-settings"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate({ enabled: s.is_enabled, slug: form.slug, changed: draft ?? {}, fromForm: true })
          }}
        >
          <label>
            주소
            <span className="pf-slug">
              <span className="muted">/p/</span>
              <input value={form.slug} onChange={(e) => edit({ slug: e.target.value.toLowerCase() })} maxLength={30} required />
            </span>
            <span className="hint">영문 소문자·숫자·하이픈 3~30자. 실명을 넣을지는 직접 고르세요.</span>
          </label>
          <label>
            공개 이름
            <input value={form.public_name} onChange={(e) => edit({ public_name: e.target.value })} maxLength={100} placeholder={s.default_name} />
          </label>
          <label>
            학교·학과
            <input value={form.affiliation} onChange={(e) => edit({ affiliation: e.target.value })} maxLength={255} placeholder="예: 중앙대학교 소프트웨어학부" />
          </label>
          <label>
            한 줄 소개
            <input value={form.headline} onChange={(e) => edit({ headline: e.target.value })} maxLength={255} />
          </label>
          {save.error && <p className="status status-error">{save.error.message}</p>}
          <button type="submit" className="primary" disabled={save.isPending}>
            저장
          </button>
        </form>
      </section>

      <section className="card" aria-label="공개할 항목">
        <h2>공개할 항목</h2>
        <h3>프로젝트</h3>
        {projects.data?.filter((p) => p.in_portfolio !== false).length === 0 && (
          <p className="placeholder">포트폴리오에 넣은 프로젝트가 없습니다.</p>
        )}
        <ul className="pf-toggles">
          {projects.data?.filter((p) => p.in_portfolio !== false).map((p) => (
            <li key={p.id}>
              <label className="check">
                <input
                  type="checkbox"
                  checked={pending.get(`project:${p.id}`, p.is_public)}
                  disabled={toggleProject.isPending}
                  onChange={(e) => {
                    pending.set(`project:${p.id}`, e.target.checked)
                    toggleProject.mutate({ id: p.id, pub: e.target.checked })
                  }}
                />{' '}
                {p.title} <span className="muted">{p.kind_label}</span>
                {p.status === 'ARCHIVED' && p.is_public && <span className="muted"> (보관 중이라 공개 화면에 나오지 않음)</span>}
              </label>
            </li>
          ))}
        </ul>
        <h3>수상·자격·어학</h3>
        {items.data?.length === 0 && <p className="placeholder">아직 없습니다.</p>}
        <ul className="pf-toggles">
          {items.data?.map((i) => (
            <li key={i.id}>
              <label className="check">
                <input
                  type="checkbox"
                  checked={pending.get(`item:${i.id}`, i.is_public)}
                  disabled={toggleItem.isPending}
                  onChange={(e) => {
                    pending.set(`item:${i.id}`, e.target.checked)
                    toggleItem.mutate({ id: i.id, pub: e.target.checked })
                  }}
                />{' '}
                {i.title}
                {i.score && ` ${i.score}`} <span className="muted">{i.kind_label}</span>
              </label>
            </li>
          ))}
        </ul>
      </section>
      <PublicProfileDraft s={s} />
    </>
  )
}

type Tab = 'projects' | 'awards' | 'profile'
const TABS: { key: Tab; label: string }[] = [
  { key: 'projects', label: '프로젝트' },
  { key: 'awards', label: '수상·자격' },
  { key: 'profile', label: '공개 프로필' },
]

function PortfolioPage({ me }: { me: Me }) {
  const [params, setParams] = useSearchParams()
  const tab = (TABS.find((t) => t.key === params.get('tab'))?.key ?? 'projects') as Tab
  return (
    <div className="page">
      <h1>포트폴리오</h1>
      <p className="lead">프로젝트·수상·자격을 모아 두고, 고른 것만 공개 프로필로 보여 줍니다.</p>
      <ProfileCard />
      <div className="tabs" role="tablist" aria-label="포트폴리오">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={tab === t.key ? 'active' : ''}
            onClick={() => setParams(t.key === 'projects' ? {} : { tab: t.key }, { replace: true })}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" aria-label={TABS.find((t) => t.key === tab)?.label}>
        {tab === 'projects' && <ProjectsTab />}
        {tab === 'awards' && <AwardsTab me={me} />}
        {tab === 'profile' && <ProfileTab />}
      </div>
    </div>
  )
}

export default PortfolioPage
