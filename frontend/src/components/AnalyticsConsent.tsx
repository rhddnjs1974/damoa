import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useLocation } from 'react-router-dom'
import { pageName, syncAnalytics, track } from '../analytics.ts'
import { meCohort, setAnalyticsConsent, type Me } from '../api/client.ts'

// 사용 통계(Amplitude) 동의(11/16 결정: 기본 꺼짐, 동의해야 보냄, EU 서버). 무엇을 보내는지 그대로 적는다
export function AnalyticsNotice() {
  return (
    <ul className="consent-list">
      <li>
        보내는 것: 연 화면의 종류(예: 과목 화면, 플래시 단어장. 주소 속 번호·검색어는 보내지 않음), 쓴 기능 종류(예: 어떤 AI 도구를
        썼는지), 다모아 사용자 번호(이메일·이름 아님), 사용자 구분(팀원인지 파일럿 참가자인지), 브라우저가 알려 주는 브라우저·운영체제 정보,
        화면을 열 때마다 새로 만드는 임의 기기 번호
      </li>
      <li>보내지 않는 것: 이메일·이름, 파일 이름·내용, 검색어, 입력 칸에 적은 글. IP 주소는 기록에 넣지 않도록 설정했습니다</li>
      <li>이 브라우저에는 사용 통계용 정보를 저장하지 않습니다</li>
      <li>받는 곳: Amplitude(미국 회사)의 EU 지역 서버. 다모아 팀이 어떤 기능을 얼마나 쓰는지 보는 데만 씁니다</li>
      <li>
        언제든 설정에서 끌 수 있고, 끄면 그 순간부터 새 기록을 만들지 않으며 아직 보내지 못한 기록도 버립니다. 동의하지 않아도 모든 기능을
        똑같이 쓸 수 있습니다
      </li>
    </ul>
  )
}

function useConsent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (consent: boolean) => setAnalyticsConsent(consent),
    onSuccess: (me) => queryClient.setQueryData(['me'], me),
  })
}

// 로그인 뒤 한 번 묻는다(받을 곳이 설정된 서버에서만). 고르기 전에는 아무것도 보내지 않는다
export function ConsentBanner({ me }: { me: Me }) {
  const save = useConsent()
  if (me.analytics.consent !== null || !me.analytics.api_key) return null
  return (
    <section className="consent-banner" aria-label="사용 통계 동의">
      <h2>사용 통계를 보내 주시겠어요?</h2>
      <p className="muted">다모아를 고치는 데 쓰려고, 어떤 화면과 기능을 쓰는지 모읍니다. 고르기 전에는 보내지 않습니다.</p>
      <AnalyticsNotice />
      <div className="consent-actions">
        <button type="button" className="primary" disabled={save.isPending} onClick={() => save.mutate(true)}>
          동의하고 보내기
        </button>
        <button type="button" disabled={save.isPending} onClick={() => save.mutate(false)}>
          보내지 않기
        </button>
      </div>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </section>
  )
}

export function AnalyticsCard({ me }: { me: Me }) {
  const save = useConsent()
  const on = me.analytics.consent === true
  const status = !on
    ? me.analytics.consent === false
      ? '보내지 않음'
      : '아직 고르지 않음(보내지 않음)'
    : me.analytics.api_key
      ? '보내는 중'
      : '동의함(이 서버에는 받을 곳이 설정돼 있지 않아 보내지 않음)'
  return (
    <section className="card" aria-label="사용 통계">
      <h2>사용 통계 보내기</h2>
      <p>
        지금: <strong>{status}</strong>
      </p>
      <AnalyticsNotice />
      <button type="button" className={on ? undefined : 'primary'} disabled={save.isPending} onClick={() => save.mutate(!on)}>
        {on ? '보내지 않기' : '동의하고 보내기'}
      </button>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </section>
  )
}

// 동의 상태를 SDK에 맞추고, 화면을 옮길 때마다 화면 이름(번호 지운 것)을 보낸다. 꺼져 있으면 아무 일도 하지 않는다
export function AnalyticsBridge({ me }: { me: Me }) {
  const location = useLocation()
  const page = pageName(location.pathname)
  const pageRef = useRef(page)
  useEffect(() => {
    pageRef.current = page // 동기화가 끝난 뒤 보낼 '지금 화면'
  }, [page])
  const { consent, api_key: apiKey, server_zone: serverZone } = me.analytics
  const cohort = meCohort(me)
  useEffect(() => {
    let cancelled = false
    void syncAnalytics({ userId: me.id, apiKey, serverZone, consent, cohort }).then(() => {
      if (!cancelled) track('page_view', { page: pageRef.current })
    })
    return () => {
      cancelled = true
    }
  }, [me.id, apiKey, serverZone, consent, cohort])
  const first = useRef(true)
  useEffect(() => {
    if (first.current) {
      first.current = false // 첫 화면은 위의 동기화가 끝난 뒤 보낸다
      return
    }
    track('page_view', { page })
  }, [page])
  return null
}
