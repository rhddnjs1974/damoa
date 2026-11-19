// 자리가 정해진 놓기 칸(11/19 4번 묶음, 후보 8): 과목 화면의 주차 목록 항목·주차 칸·강의안 항목·과제 카드.
// 끄는 동안 칸을 표시하고 페이지 덮개에 '놓으면 OO · N주차에 넣습니다'를 띄운다. 페이지 전체 놓기(자동 분류)보다 먼저 받는다.
// 홈 달력 날짜 칸도 같은 훅에 { date: 'YYYY-MM-DD' }를 주면 된다(칸에 data-date 속성).
import { useEffect, useState, type DragEvent } from 'react'
import { isFileDrag, useUpload, type DropTarget } from './state.ts'

export type DropZoneProps = {
  onDragOver: (e: DragEvent<HTMLElement>) => void
  onDragLeave: (e: DragEvent<HTMLElement>) => void
  onDrop: (e: DragEvent<HTMLElement>) => void
}

export function useDropZone(target: DropTarget, hint: string): { over: boolean; zone: DropZoneProps } {
  const { busy, dropFrom, setDropHint } = useUpload()
  const [over, setOver] = useState(false)
  // 칸이 겹친다(주차 칸 안에 강의안 항목·과제 카드). 안쪽 칸으로 들어가면 바깥 칸의 dragleave는 칸 안이라 무시되고,
  // 안쪽 칸이 drop을 막으므로 바깥 칸은 놓은 뒤에도 켜진 채로 남았다(놓은 자리에는 dragleave가 오지 않는다).
  // 그래서 켜져 있는 동안 창 전체의 drop·dragend를 capture로 들어 끈다(App.tsx PageDrop의 reset과 같은 방식)
  useEffect(() => {
    if (!over) return
    const reset = () => setOver(false)
    window.addEventListener('drop', reset, true)
    window.addEventListener('dragend', reset, true)
    return () => {
      window.removeEventListener('drop', reset, true)
      window.removeEventListener('dragend', reset, true)
    }
  }, [over])
  const zone: DropZoneProps = {
    onDragOver: (e) => {
      if (!isFileDrag(e.dataTransfer)) return
      e.preventDefault()
      e.stopPropagation() // 바깥 칸·페이지 전체 놓기가 받지 않게(안쪽 칸의 안내가 남는다)
      setOver(true)
      setDropHint(busy ? '올리는 중입니다. 끝난 뒤 다시 놓아 주세요' : hint)
    },
    onDragLeave: (e) => {
      // 칸 안의 다른 요소로 옮겨 갈 때도 dragleave가 온다. 칸 밖으로 나갈 때만 끈다
      if (e.currentTarget.contains(e.relatedTarget as Node | null)) return
      setOver(false)
      setDropHint(null)
    },
    onDrop: (e) => {
      if (!isFileDrag(e.dataTransfer)) return
      e.preventDefault()
      e.stopPropagation()
      setOver(false)
      setDropHint(null)
      dropFrom(e.dataTransfer, target) // 결과는 판단 창에 뜬다
    },
  }
  return { over, zone }
}

// 놓기 안내 문구. week가 없으면 과목만(주차는 서버가 이름·날짜로 찾음)
export function placeHint(courseName: string, week: number | null | undefined): string {
  return week != null ? `놓으면 ${courseName} · ${week}주차에 넣습니다` : `놓으면 ${courseName}에 넣습니다(주차는 이름·날짜로 찾습니다)`
}
