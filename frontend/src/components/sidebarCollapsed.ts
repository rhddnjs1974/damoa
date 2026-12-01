// 사이드바 접기(12/2, 김민성 시안 ①) 상태. 이 브라우저에만 기억한다(사람마다 편의 설정).
import { useState } from 'react'

const STORE_KEY = 'damoa.sidebar-collapsed'

function read(): boolean {
  try {
    return window.localStorage.getItem(STORE_KEY) === '1'
  } catch {
    return false
  }
}

function write(collapsed: boolean): void {
  try {
    window.localStorage.setItem(STORE_KEY, collapsed ? '1' : '0')
  } catch {
    // 저장할 수 없는 브라우저(사생활 보호 창 등)면 이 화면을 여는 동안만 기억한다
  }
}

export function useSidebarCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(read)
  const toggle = () => {
    const next = !collapsed
    setCollapsed(next)
    write(next)
  }
  return [collapsed, toggle]
}
