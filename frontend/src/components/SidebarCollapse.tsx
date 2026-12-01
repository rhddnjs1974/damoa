// 사이드바 접기 단추와 접힌 사이드바의 이름 말풍선(12/2, 김민성 시안 ①, docs/plan-2026-12-02.md).
// 넓은 화면(761px 이상)에서만 쓴다. 휴대폰 폭은 지금의 '메뉴' 서랍 그대로이고 이 단추는 CSS로 숨는다.
// 접으면 메뉴 이름은 화면 낭독기에만 남고(.nav-label), 마우스를 올리거나 키보드로 초점이 오면 오른쪽에 이름을 띄운다.
// 사이드바는 세로로 스크롤되는 칸(overflow)이라 그 안에 말풍선을 두면 잘린다. 그래서 화면 기준(fixed) 위치로 띄운다.
import { useEffect, useState } from 'react'
import Icon from './Icon.tsx'
import './SidebarCollapse.css'

const WIDE = '(min-width: 761px)'

type Tip = { text: string; top: number; left: number }

// 말풍선 글: data-tip이 있으면 그 값, 없으면 메뉴 이름. 처리할 일 숫자가 있으면 그 설명을 붙인다
function tipText(el: Element): string | null {
  const label = el.getAttribute('data-tip') ?? el.querySelector('.nav-label')?.textContent?.trim()
  if (!label) return null
  const count = el.querySelector('.nav-count')?.getAttribute('title')
  return count ? `${label} · ${count}` : label
}

function SidebarCollapse({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  const [tip, setTip] = useState<Tip | null>(null)
  useEffect(() => {
    if (!collapsed) return
    const menu = document.getElementById('main-menu')
    if (!menu) return
    const show = (e: Event) => {
      const target = e.target instanceof Element ? e.target : null
      const el = target?.closest('.nav-link, [data-tip]')
      if (!el || !menu.contains(el) || !window.matchMedia(WIDE).matches) {
        setTip(null)
        return
      }
      const text = tipText(el)
      const r = el.getBoundingClientRect()
      setTip(text ? { text, top: r.top + r.height / 2, left: r.right + 8 } : null)
    }
    const hide = () => setTip(null)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setTip(null)
    }
    menu.addEventListener('pointerover', show)
    menu.addEventListener('focusin', show)
    menu.addEventListener('pointerleave', hide)
    menu.addEventListener('focusout', hide)
    menu.addEventListener('scroll', hide)
    menu.addEventListener('keydown', onKey)
    return () => {
      menu.removeEventListener('pointerover', show)
      menu.removeEventListener('focusin', show)
      menu.removeEventListener('pointerleave', hide)
      menu.removeEventListener('focusout', hide)
      menu.removeEventListener('scroll', hide)
      menu.removeEventListener('keydown', onKey)
    }
  }, [collapsed])
  const label = collapsed ? '사이드바 펼치기' : '사이드바 접기'
  return (
    <>
      <button
        type="button"
        className="sidebar-toggle"
        aria-label={label}
        aria-expanded={!collapsed}
        aria-controls="main-menu"
        data-tip={label}
        onClick={() => {
          setTip(null)
          onToggle()
        }}
      >
        <Icon name={collapsed ? 'chevron-right' : 'chevron-left'} size={16} />
      </button>
      {/* 이름은 링크 안 글(.nav-label)로 이미 읽히므로 말풍선은 화면 낭독기에서 뺀다 */}
      {collapsed && tip && (
        <div className="sidebar-tip" style={{ top: tip.top, left: tip.left }} aria-hidden="true">
          {tip.text}
        </div>
      )}
    </>
  )
}

export default SidebarCollapse
