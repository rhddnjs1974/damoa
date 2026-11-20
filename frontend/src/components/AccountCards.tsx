import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { resetAnalytics } from '../analytics.ts'
import {
  changePassword,
  deleteAccount,
  deleteEclassData,
  DELETE_CONFIRM_TEXT,
  getEclassData,
  isPilot,
  issueResetCode,
  type EclassData,
  type Me,
  type ResetCode,
} from '../api/client.ts'

// 설정 화면의 계정 관리 카드(11/20 6번 묶음, 후보 5). 서버: backend/app/api/account.py

// 파일럿 참가자는 eClass를 연결하지 않는다(외부 참가자, Instructure 정책). 토큰 카드 자리에 보인다
export function PilotEclassNote() {
  return (
    <section className="card">
      <h2>내 eClass 연결</h2>
      <p className="muted">
        파일럿 참가자는 eClass를 연결하지 않고 씁니다. 자료는 직접 올리거나 <Link to="/local">PC 로컬 폴더</Link>에서 골라 올려 주세요.
      </p>
    </section>
  )
}

export function PasswordCard() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [again, setAgain] = useState('')
  const [mismatch, setMismatch] = useState(false)
  const save = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: () => {
      setCurrent('')
      setNext('')
      setAgain('')
    },
  })
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (next !== again) {
      setMismatch(true)
      return
    }
    setMismatch(false)
    save.mutate()
  }
  return (
    <section className="card" aria-labelledby="password-card-title">
      <h2 id="password-card-title">비밀번호 바꾸기</h2>
      <p className="muted">바꾸면 다른 기기의 로그인은 모두 풀리고, 지금 쓰는 이 기기만 로그인이 유지됩니다.</p>
      <form className="form account-form" onSubmit={onSubmit}>
        <label>
          지금 비밀번호
          <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required />
        </label>
        <label>
          새 비밀번호 <span className="hint">8자 이상</span>
          <input
            type="password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            autoComplete="new-password"
            minLength={8}
            required
          />
        </label>
        <label>
          새 비밀번호 한 번 더
          <input
            type="password"
            value={again}
            onChange={(e) => setAgain(e.target.value)}
            autoComplete="new-password"
            minLength={8}
            required
          />
        </label>
        {mismatch && <p className="status status-error">새 비밀번호 두 칸이 다릅니다</p>}
        {save.error && <p className="status status-error">{save.error.message}</p>}
        {save.isSuccess && <p className="status status-ok">비밀번호를 바꿨습니다. 다른 기기의 로그인은 풀렸습니다.</p>}
        <div>
          <button type="submit" className="primary" disabled={save.isPending}>
            {save.isPending ? '바꾸는 중…' : '비밀번호 바꾸기'}
          </button>
        </div>
      </form>
    </section>
  )
}

function eclassSummary(d: EclassData): string {
  return [
    `학기 ${d.terms}개`,
    `과목 ${d.courses}개`,
    `과제 ${d.assignments}개`,
    `제출물 첨부 ${d.files}개`,
    `eClass 일정·공지 ${d.calendar_events}개`,
  ].join(', ')
}

export function EclassDataCard({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const counts = useQuery({ queryKey: ['eclass-data'], queryFn: getEclassData, enabled: open })
  const remove = useMutation({
    mutationFn: deleteEclassData,
    onSuccess: () => {
      setOpen(false)
      // 과목·홈·검색 등 거의 모든 화면이 바뀐다. 로그인 정보까지 다시 읽는다
      void queryClient.invalidateQueries()
    },
  })
  if (isPilot(me)) return null
  const d = counts.data
  return (
    <section className="card" aria-labelledby="eclass-data-title">
      <h2 id="eclass-data-title">eClass에서 가져온 데이터만 지우기</h2>
      <p className="muted">
        eClass 연결(저장한 토큰)과 동기화로 가져온 학기·과목·과제·제출물·주차·강의 자료 목록·eClass 일정을 지웁니다. 내가 올린 파일은
        남지만 과목 연결과 과제에 붙인 연결이 풀려 과목 없는 파일이 됩니다. 내 동기화 기록은 과목·학기 이름과 eClass 번호를 지우고 개수만 남깁니다.
      </p>
      {remove.isSuccess && (
        <p className="status status-ok">
          지웠습니다({eclassSummary(remove.data)}). 다시 쓰려면 위에서 eClass 토큰을 새로 넣고 동기화하세요.
        </p>
      )}
      {!open ? (
        <button type="button" className="danger" onClick={() => setOpen(true)}>
          eClass 데이터 지우기…
        </button>
      ) : (
        <div className="danger-zone">
          {counts.isPending && <p className="muted">개수를 세는 중…</p>}
          {counts.error && <p className="status status-error">{counts.error.message}</p>}
          {d && (
            <ul className="consent-list">
              <li>
                지우는 것: {d.connected ? 'eClass 연결(저장한 토큰), ' : ''}
                {eclassSummary(d)}
              </li>
              <li>
                함께 지워지는 것: 이 과목들에서 만든 AI 결과물 {d.artifacts}개(프로젝트에도 넣은 결과물은 남고 과목 연결만 풀림), eClass
                과제에 붙인 내 파일 연결 {d.assignment_links}개(파일은 남음), eClass 제출물에서 고른 자료 찾기 실험 힌트 구절
              </li>
              <li>
                남는 것: 내가 올린 파일. 그중 {d.my_files_unlinked}개는 과목·주차 연결이 풀립니다. 직접 넣은 달력 일정도 남습니다. 동기화
                기록은 개수만 남습니다
              </li>
              <li>
                되돌릴 수 없습니다. eClass 쪽 데이터는 그대로이니 다시 연결해 동기화하면 다시 가져옵니다. 과제에 붙인 내 파일 연결은 다시
                동기화해도 돌아오지 않습니다
              </li>
            </ul>
          )}
          {remove.error && <p className="status status-error">{remove.error.message}</p>}
          <div className="consent-actions">
            <button type="button" className="danger" disabled={!d || remove.isPending} onClick={() => remove.mutate()}>
              {remove.isPending ? '지우는 중…' : '지우기'}
            </button>
            <button type="button" onClick={() => setOpen(false)} disabled={remove.isPending}>
              그만두기
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

export function DeleteAccountCard() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const remove = useMutation({
    mutationFn: () => deleteAccount(password, confirm),
    onSuccess: () => {
      resetAnalytics()
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
      navigate('/', { state: { accountDeleted: true } })
      queryClient.setQueryData(['me'], null)
    },
  })
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    remove.mutate()
  }
  return (
    <section className="card" aria-labelledby="delete-account-title">
      <h2 id="delete-account-title">탈퇴하고 내 데이터 지우기</h2>
      <p className="muted">
        계정, 올린 파일과 그 실물, eClass에서 가져온 데이터, AI 결과물, 포트폴리오, 달력 일정, 보낸 의견 글을 모두 지웁니다. 지표용
        기록은 사람 번호를 비워 남깁니다(검색어는 지우고 동기화 기록은 개수만). Amplitude로 이미 보낸 사용 통계는 다모아가 지우지
        못합니다(<Link to="/privacy">개인정보 처리 안내</Link> 4번).
      </p>
      {!open ? (
        <button type="button" className="danger" onClick={() => setOpen(true)}>
          탈퇴하기…
        </button>
      ) : (
        <form className="form account-form danger-zone" onSubmit={onSubmit}>
          <p className="status status-error">되돌릴 수 없습니다. 지운 뒤에는 같은 이메일로 다시 가입해도 예전 자료가 돌아오지 않습니다.</p>
          <label>
            비밀번호
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
          </label>
          <label>
            확인 <span className="hint">아래 칸에 '{DELETE_CONFIRM_TEXT}'라고 적어 주세요</span>
            <input type="text" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" required />
          </label>
          {remove.error && <p className="status status-error">{remove.error.message}</p>}
          <div className="consent-actions">
            <button
              type="submit"
              className="danger"
              disabled={remove.isPending || confirm.trim() !== DELETE_CONFIRM_TEXT || !password}
            >
              {remove.isPending ? '지우는 중…' : '탈퇴하고 지우기'}
            </button>
            <button type="button" onClick={() => setOpen(false)} disabled={remove.isPending}>
              그만두기
            </button>
          </div>
        </form>
      )}
    </section>
  )
}

// 관리자만: 비밀번호를 잊은 사용자에게 줄 재설정 코드 발급. 코드는 이 화면에서 한 번만 보인다(서버에는 해시만)
export function AdminResetCard() {
  const [email, setEmail] = useState('')
  const [issued, setIssued] = useState<(ResetCode & { email: string }) | null>(null)
  const issue = useMutation({
    mutationFn: () => issueResetCode(email.trim()),
    onSuccess: (code) => setIssued({ ...code, email: email.trim() }),
  })
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    setIssued(null)
    issue.mutate()
  }
  return (
    <section className="card" aria-labelledby="admin-reset-title">
      <h2 id="admin-reset-title">관리: 비밀번호 재설정 코드</h2>
      <p className="muted">
        비밀번호를 잊은 사람의 이메일을 넣으면 1시간 동안 한 번 쓸 수 있는 코드를 만듭니다. 본인인지 확인한 뒤 코드를 직접 전해 주세요.
        새로 만들면 전에 만든 코드는 쓸 수 없습니다.
      </p>
      <form className="form account-form" onSubmit={onSubmit}>
        <label>
          사용자 이메일
          <input
            type="email"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value)
              setIssued(null)
            }}
            autoComplete="off"
            required
          />
        </label>
        {issue.error && <p className="status status-error">{issue.error.message}</p>}
        <div>
          <button type="submit" className="primary" disabled={issue.isPending}>
            코드 만들기
          </button>
        </div>
      </form>
      {issued && (
        <div className="reset-code" role="status">
          <div className="muted">{issued.email}의 재설정 코드</div>
          <output className="reset-code-value">{issued.code}</output>
          <div className="muted">
            {new Date(issued.expires_at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}까지. 이 화면을 떠나면 다시 볼 수
            없습니다.
          </div>
        </div>
      )}
    </section>
  )
}
