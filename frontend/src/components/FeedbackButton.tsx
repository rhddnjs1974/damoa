// 앱 안 의견 보내기(11/20 6번 묶음, 후보 19). 위쪽 막대의 '의견 보내기'와 오류 화면의 '문제 알리기'(종류를 오류로 미리 채움).
// 함께 보내는 것은 지금 화면 경로(질의 문자열 없이)와 브라우저 이름·판뿐이다. 파일 내용·토큰·검색어는 넣지 않는다.
// 오류 화면은 react-query·라우터 밖에서도 그려질 수 있어, 이 창은 둘 다 쓰지 않는다(상태는 useState, 경로는 window.location).
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { sendFeedback, type FeedbackKind } from '../api/client.ts'
import Icon from './Icon.tsx'

const BODY_MAX = 2000 // 서버 FEEDBACK_BODY_MAX와 같게

const KINDS: { key: FeedbackKind; label: string }[] = [
  { key: 'inconvenience', label: '불편' },
  { key: 'bug', label: '오류' },
  { key: 'suggestion', label: '제안' },
]

// 브라우저 이름과 큰 판만(예: "Chrome 131"). 전체 사용자 에이전트 문자열은 보내지 않는다
function browserLabel(): string | null {
  const nav = navigator as Navigator & { userAgentData?: { brands?: { brand: string; version: string }[] } }
  const brand = nav.userAgentData?.brands?.find((b) => !/not.?a.?brand|chromium/i.test(b.brand))
  if (brand) return `${brand.brand} ${brand.version}`
  const ua = navigator.userAgent
  const rules: [RegExp, string][] = [
    [/Edg\/(\d+)/, 'Edge'],
    [/SamsungBrowser\/(\d+)/, 'Samsung Internet'],
    [/Whale\/(\d+)/, 'Whale'],
    [/Firefox\/(\d+)/, 'Firefox'],
    [/Chrome\/(\d+)/, 'Chrome'],
    [/Version\/(\d+).*Safari/, 'Safari'],
  ]
  for (const [re, name] of rules) {
    const m = ua.match(re)
    if (m) return `${name} ${m[1]}`
  }
  return null
}

function FeedbackDialog({ initialKind, onClose }: { initialKind: FeedbackKind; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [kind, setKind] = useState<FeedbackKind>(initialKind)
  const [body, setBody] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState(false)
  // 연 때의 화면 경로와 브라우저(창을 여는 동안 바뀌지 않는다)
  const [path] = useState(() => window.location.pathname)
  const [browser] = useState(browserLabel)

  useEffect(() => {
    const dialog = ref.current
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      if (dialog?.open) dialog.close()
      opener?.focus() // 닫으면 누른 버튼으로 돌아간다
    }
  }, [])

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!body.trim() || sending) return
    setSending(true)
    setError(null)
    try {
      await sendFeedback({ kind, body: body.trim(), path, browser })
      setSent(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : '보내지 못했습니다. 잠시 뒤 다시 해 주세요')
    } finally {
      setSending(false)
    }
  }

  return (
    <dialog
      ref={ref}
      className="fb-dialog"
      aria-labelledby="fb-title"
      onCancel={(e) => {
        e.preventDefault() // Esc: 화면 상태로 닫는다
        onClose()
      }}
    >
      <div className="fb-head">
        <h2 id="fb-title">의견 보내기</h2>
        <button type="button" onClick={onClose}>
          닫기
        </button>
      </div>
      {sent ? (
        <div className="fb-done">
          <p className="status status-ok" role="status">
            보냈습니다. 다모아 팀이 읽고 고칠 때 참고합니다.
          </p>
          <button type="button" className="primary" onClick={onClose}>
            확인
          </button>
        </div>
      ) : (
        <form className="form" onSubmit={(e) => void onSubmit(e)}>
          <div className="segmented" role="group" aria-label="종류">
            {KINDS.map((k) => (
              <button key={k.key} type="button" aria-pressed={kind === k.key} onClick={() => setKind(k.key)}>
                {k.label}
              </button>
            ))}
          </div>
          <label>
            내용
            <textarea
              className="fb-body"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              maxLength={BODY_MAX}
              rows={6}
              required
              autoFocus
              placeholder={
                kind === 'bug' ? '무엇을 하다가 어떤 문제가 생겼는지 적어 주세요' : kind === 'suggestion' ? '있으면 좋을 기능이나 바꿀 점' : '불편했던 점'
              }
            />
            <span className="hint">
              {body.length.toLocaleString()} / {BODY_MAX.toLocaleString()}자
            </span>
          </label>
          <p className="muted fb-attached">
            함께 보내는 것: 지금 화면 경로({path}){browser ? `, 브라우저(${browser})` : ''}. 파일 내용과 검색어는 넣지 않습니다. 보낸 글은
            다모아 팀(관리자)만 보고, 관리자 화면에는 이름·이메일 없이 글만 보입니다.
          </p>
          {error && (
            <p className="status status-error" role="alert">
              {error}
            </p>
          )}
          <div className="fb-actions">
            <button type="submit" className="primary" disabled={sending || !body.trim()}>
              {sending ? '보내는 중…' : '보내기'}
            </button>
          </div>
        </form>
      )}
    </dialog>
  )
}

export function FeedbackButton({
  kind = 'inconvenience',
  label = '의견 보내기',
  className = 'fb-open',
  icon = false,
}: {
  kind?: FeedbackKind
  label?: string
  className?: string
  icon?: boolean // 위쪽 막대의 버튼처럼 말풍선 아이콘을 앞에 붙일 때(11/20 7번 묶음)
}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" className={className} onClick={() => setOpen(true)} aria-haspopup="dialog" aria-label={label}>
        {icon && <Icon name="feedback" size={16} />}
        {/* 11/29 휴대폰 위쪽 막대에서는 글자를 숨기고 아이콘만(aria-label은 그대로) */}
        <span className="fb-open-label">{label}</span>
      </button>
      {open && <FeedbackDialog initialKind={kind} onClose={() => setOpen(false)} />}
    </>
  )
}
