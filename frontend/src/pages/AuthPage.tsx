import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { login, signup } from '../api/client.ts'

// 로그인·가입(11/15 결정: 팀원별 계정, 가입 코드를 아는 사람만 가입)
function AuthPage() {
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [code, setCode] = useState('')

  const submit = useMutation({
    mutationFn: () =>
      mode === 'login'
        ? login(email, password)
        : signup({ email, password, display_name: name, signup_code: code }),
    onSuccess: (me) => queryClient.setQueryData(['me'], me),
  })

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    submit.mutate()
  }

  return (
    <div className="auth">
      <div className="auth-card">
        <div className="brand">
          <span className="brand-mark">D</span>
          <span className="brand-name">다모아</span>
          <span className="brand-sub">DAMOA</span>
        </div>
        <div className="tabs" role="tablist">
          <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => setMode('login')}>
            로그인
          </button>
          <button type="button" className={mode === 'signup' ? 'active' : ''} onClick={() => setMode('signup')}>
            가입
          </button>
        </div>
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
          <label>
            비밀번호 {mode === 'signup' && <span className="hint">8자 이상</span>}
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              minLength={mode === 'signup' ? 8 : undefined}
              required
            />
          </label>
          {mode === 'signup' && (
            <label>
              가입 코드 <span className="hint">팀장에게 받은 코드</span>
              <input type="text" value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" required />
            </label>
          )}
          {submit.error && <p className="status status-error">{submit.error.message}</p>}
          <button type="submit" className="primary" disabled={submit.isPending}>
            {mode === 'login' ? '로그인' : '가입하고 시작하기'}
          </button>
        </form>
      </div>
    </div>
  )
}

export default AuthPage
