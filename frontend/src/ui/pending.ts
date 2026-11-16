import { notifyManager } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'

// 저장 중인 체크박스·스위치 값(11/16, 스테이징과 내 PC에서 간헐적으로 '눌러도 바뀌지 않음'이 나던 것).
// mutation.variables로 보여 주면 react-query가 상태 알림을 한 박자 뒤(setTimeout 0)에 보내서, 클릭 직후 React가
// 이전 값으로 되돌렸다가 다시 바꾼다(깜빡임, 시험에서는 '상태가 안 바뀜'). 클릭 처리 안에서 바로 이 값을 정한다.
// 지우는 때(11/16 검토): 같은 칸에 걸린 저장이 모두 끝났을 때만(여러 번 눌러도 마지막 선택이 보이게), 그리고
// react-query가 새 값을 화면에 알린 뒤에(notifyManager 순서, 부모가 넘겨준 값이 아직 옛 값인 채로 깜빡이지 않게).
export function usePending<V>() {
  const [values, setValues] = useState<ReadonlyMap<string, V>>(new Map())
  const inflight = useRef(new Map<string, number>())
  const set = useCallback((key: string, value: V) => {
    inflight.current.set(key, (inflight.current.get(key) ?? 0) + 1)
    setValues((m) => new Map(m).set(key, value))
  }, [])
  // 저장 하나가 끝날 때(성공·실패 모두) 부른다
  const settle = useCallback((key: string) => {
    notifyManager.schedule(() => {
      const left = (inflight.current.get(key) ?? 1) - 1
      if (left > 0) {
        inflight.current.set(key, left)
        return
      }
      inflight.current.delete(key)
      setValues((m) => {
        if (!m.has(key)) return m
        const next = new Map(m)
        next.delete(key)
        return next
      })
    })
  }, [])
  const get = (key: string, saved: V): V => (values.has(key) ? (values.get(key) as V) : saved)
  return { get, set, settle }
}
