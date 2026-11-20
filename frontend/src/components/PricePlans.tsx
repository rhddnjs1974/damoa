// 요금 안내 시안과 가격 반응(11/20 6번 묶음, 후보 21). 결제는 없다. 반응만 기록한다.
// 보이는 곳: AI 도구 하루 상한에 닿았을 때 안내 아래(where=ai_limit), 설정 화면 카드(where=settings).
// 기록(event_logs): price.shown(안내를 봄, 같은 자리는 하루 한 번), price.response(plan·answer·where만).
// 같은 사람이 여러 번 눌러도 관리자 집계는 사람당 마지막 응답만 센다. 요금안·가격은 서버 설정(PRICE_PLANS)에서 온다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { getPricing, recordPriceShown, sendPriceResponse, type PriceAnswer, type PricePlan, type PriceWhere } from '../api/client.ts'

function won(value: number): string {
  return value === 0 ? '무료' : `월 ${value.toLocaleString('ko-KR')}원`
}

function answerText(last: PriceAnswer, plans: PricePlan[]): string {
  const plan = plans.find((p) => p.key === last.plan)
  const what = plan ? `${plan.name}(${won(plan.monthly_krw)})` : last.plan ? '지금은 없는 요금안' : '요금안 고르지 않음'
  return `${what}, ${last.answer === 'yes' ? '이 가격이면 쓰겠다' : '안 쓰겠다'}`
}

function PricePlans({ where }: { where: PriceWhere }) {
  const queryClient = useQueryClient()
  const pricing = useQuery({ queryKey: ['pricing'], queryFn: getPricing, staleTime: 60_000 })
  const [plan, setPlan] = useState<string | null>(null)
  // 안내를 봄: 이 자리가 처음 그려질 때 한 번(서버도 같은 자리는 하루 한 번만 남긴다)
  const shown = useRef(false)
  const loaded = !!pricing.data
  useEffect(() => {
    if (!loaded || shown.current) return
    shown.current = true
    recordPriceShown(where).catch(() => {
      // 기록 실패는 화면에 알리지 않는다(안내는 그대로 보인다)
    })
  }, [loaded, where])
  const answer = useMutation({
    mutationFn: (value: 'yes' | 'no') => sendPriceResponse({ plan, answer: value, where }),
    onSuccess: (last) => {
      queryClient.setQueryData<Awaited<ReturnType<typeof getPricing>>>(['pricing'], (old) => (old ? { ...old, last } : old))
    },
  })

  const data = pricing.data
  const Wrap = where === 'settings' ? 'section' : 'div'
  return (
    <Wrap className={where === 'settings' ? 'card price' : 'price price-inline'} aria-labelledby={`price-title-${where}`}>
      <h2 id={`price-title-${where}`}>요금 안내 시안</h2>
      <p className="price-note">
        <strong>결제는 없습니다.</strong> 실제로 돈을 받지 않고, 어떤 가격이면 쓸지 반응만 모읍니다. 시안 가격, 설문 Q21·Q22 결과로 바꿈.
      </p>
      {pricing.isPending && <p className="muted">불러오는 중…</p>}
      {pricing.error && <p className="status status-error">{pricing.error.message}</p>}
      {data && (
        <>
          <div className="price-plans" role="radiogroup" aria-label="요금안">
            {data.plans.map((p) => (
              <label key={p.key} className={`price-plan ${plan === p.key ? 'price-plan-on' : ''}`}>
                <input type="radio" name={`price-plan-${where}`} value={p.key} checked={plan === p.key} onChange={() => setPlan(p.key)} />
                <span className="price-plan-name">{p.name}</span>
                <span className="price-plan-won">{won(p.monthly_krw)}</span>
                {p.features.length > 0 && (
                  <ul className="price-plan-features">
                    {p.features.map((f) => (
                      <li key={f}>{f}</li>
                    ))}
                  </ul>
                )}
              </label>
            ))}
          </div>
          <div className="price-actions">
            <button type="button" className="primary" disabled={!plan || answer.isPending} onClick={() => answer.mutate('yes')}>
              이 가격이면 쓰겠다
            </button>
            <button type="button" disabled={answer.isPending} onClick={() => answer.mutate('no')}>
              {plan ? '이 가격이면 안 쓰겠다' : '어느 요금안도 안 쓰겠다'}
            </button>
          </div>
          {answer.error && <p className="status status-error">{answer.error.message}</p>}
          {data.last && (
            <p className="muted" role="status">
              남긴 답: {answerText(data.last, data.plans)}. 다시 누르면 마지막 답으로 바뀝니다.
            </p>
          )}
          <p className="muted price-privacy">기록하는 것: 고른 요금안, 쓰겠다·안 쓰겠다, 이 안내를 본 자리(AI 도구 또는 설정).</p>
        </>
      )}
    </Wrap>
  )
}

export default PricePlans
