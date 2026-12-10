import Icon from '../components/Icon.tsx'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useLocation } from 'react-router-dom'
import { getPrivacyInfo, login, resetPassword, signupWithConsent } from '../api/client.ts'

type Mode = 'login' | 'signup' | 'reset'

// 로그인·가입(11/15 결정: 가입 코드를 아는 사람만 가입). 11/20 6번 묶음: 팀원 코드와 파일럿 참가자 코드를 같은 칸에 넣는다,
// 가입할 때 개인정보 처리 안내 동의(필수), 비밀번호를 잊었을 때 관리자에게 받은 재설정 코드로 바꾸기(메일은 보내지 않음)
function AuthPage() {
  const queryClient = useQueryClient()
  const location = useLocation()
  const accountDeleted = (location.state as { accountDeleted?: boolean } | null)?.accountDeleted === true
  const [mode, setMode] = useState<Mode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [agreed, setAgreed] = useState(false)
  const [resetCode, setResetCode] = useState('')
  const [resetDone, setResetDone] = useState(false)
  // 비밀번호 재설정 안내에 문의 연락처를 보인다(없으면 다모아 팀에 직접)
  const privacy = useQuery({ queryKey: ['privacy'], queryFn: getPrivacyInfo, enabled: mode === 'reset', staleTime: 5 * 60_000 })

  const submit = useMutation({
    mutationFn: () =>
      mode === 'login'
        ? login(email, password)
        : signupWithConsent({ email, password, display_name: name, signup_code: code, privacy_agreed: agreed }),
    onSuccess: (me) => queryClient.setQueryData(['me'], me),
  })
  const reset = useMutation({
    mutationFn: () => resetPassword(email, resetCode, password),
    onSuccess: () => {
      setResetDone(true)
      setResetCode('')
      setPassword('')
      setMode('login')
    },
  })

  const switchTo = (next: Mode) => {
    setMode(next)
    submit.reset()
    reset.reset()
    if (next !== 'login') setResetDone(false)
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (mode === 'reset') reset.mutate()
    else submit.mutate()
  }

  const error = mode === 'reset' ? reset.error : submit.error
  const pending = mode === 'reset' ? reset.isPending : submit.isPending

  return (
    <div className="auth auth-split">
      {/* 12/9 전면 개편: 왼쪽은 다모아가 하는 일, 오른쪽은 로그인 */}
      <aside className="auth-side" aria-label="다모아 소개">
        <div className="brand">
          <span className="brand-mark">D</span>
          <span className="brand-name">다모아</span>
        </div>
        <div className="auth-side-body">
          <h1>eClass의 과목·과제·강의 자료를 학기별로 한곳에 모읍니다</h1>
          <ul className="auth-points">
            <li>
              <Icon name="timeline" size={20} />
              <span>
                <b>과제와 강의 영상 마감을 달력 하나로</b>
                eClass에서 가져온 마감과 출석 기간을 내 일정과 함께 봅니다.
              </span>
            </li>
            <li>
              <Icon name="summary" size={20} />
              <span>
                <b>강의안을 쪽마다 해설과 함께</b>
                강의 흐름을 먼저 읽고 슬라이드마다 설명을 붙입니다.
              </span>
            </li>
            <li>
              <Icon name="folder" size={20} />
              <span>
                <b>과목별 강의안 요약본과 자료 정리</b>
                올린 필기·과제·강의 자료를 과목과 주차를 찾아 넣습니다.
              </span>
            </li>
          </ul>
        </div>
        <p className="auth-side-foot">캡스톤디자인 다모아 팀</p>
      </aside>
      <div className="auth-card">
        <div className="auth-card-head">
          <h2>{mode === 'signup' ? '다모아 시작하기' : mode === 'reset' ? '비밀번호 다시 정하기' : '다시 오신 것을 환영합니다'}</h2>
          <p className="muted">{mode === 'signup' ? '가입 코드를 받은 학생만 가입할 수 있습니다.' : '가입한 이메일과 비밀번호로 로그인해 주세요.'}</p>
        </div>
        {accountDeleted && <p className="status status-ok">탈퇴했습니다. 계정과 올린 파일을 지웠습니다.</p>}
        <div className="tabs" role="tablist">
          <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => switchTo('login')}>
            로그인
          </button>
          <button type="button" className={mode === 'signup' ? 'active' : ''} onClick={() => switchTo('signup')}>
            가입
          </button>
        </div>
        {mode === 'reset' && (
          <div className="auth-help">
            <h2>비밀번호 다시 정하기</h2>
            <p className="muted">
              다모아 팀 관리자에게 가입한 이메일을 알려 주고 재설정 코드(8자리)를 받아 넣어 주세요. 코드는 1시간 동안 한 번만 쓸 수
              있습니다.
              {privacy.data?.contact && ` 연락처: ${privacy.data.contact}`}
            </p>
          </div>
        )}
        {resetDone && mode === 'login' && <p className="status status-ok">비밀번호를 바꿨습니다. 새 비밀번호로 로그인해 주세요.</p>}
        <form className="form" onSubmit={onSubmit}>
          {mode === 'signup' && (
            <label>
              이름
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" required />
            </label>
          )}
          <label>
            이메일
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
          </label>
          {mode === 'reset' && (
            <label>
              재설정 코드
              <input
                type="text"
                value={resetCode}
                onChange={(e) => setResetCode(e.target.value)}
                autoComplete="one-time-code"
                maxLength={20}
                required
              />
            </label>
          )}
          <label>
            {mode === 'reset' ? '새 비밀번호' : '비밀번호'} {mode !== 'login' && <span className="hint">8자 이상</span>}
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              minLength={mode === 'login' ? undefined : 8}
              required
            />
          </label>
          {mode === 'signup' && (
            <>
              <label>
                가입 코드
                <input type="text" value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" required />
              </label>
              <label className="check">
                <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} required />
                <span>
                  <a href="/privacy" target="_blank" rel="noopener">
                    개인정보 처리 안내
                  </a>
                  를 읽었고 동의합니다(필수)
                </span>
              </label>
            </>
          )}
          {error && <p className="status status-error">{error.message}</p>}
          <button type="submit" className="primary" disabled={pending || (mode === 'signup' && !agreed)}>
            {mode === 'login' ? '로그인' : mode === 'signup' ? '가입하고 시작하기' : '비밀번호 바꾸기'}
          </button>
        </form>
        {mode === 'login' && (
          <p className="auth-foot">
            <button type="button" className="link-button" onClick={() => switchTo('reset')}>
              비밀번호를 잊었어요
            </button>
          </p>
        )}
        {mode === 'reset' && (
          <p className="auth-foot">
            <button type="button" className="link-button" onClick={() => switchTo('login')}>
              로그인으로 돌아가기
            </button>
          </p>
        )}
        <p className="auth-foot">
          <a href="/privacy" target="_blank" rel="noopener">
            개인정보 처리 안내
          </a>
        </p>
      </div>
    </div>
  )
}

export default AuthPage
