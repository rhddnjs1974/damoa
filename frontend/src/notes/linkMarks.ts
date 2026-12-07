import { createContext } from 'react'

// 12/7 시험 대비 화면 '이전 과목과 연결 보기': 켜면 문단 안의 연결된 낱말에 표시를 붙이고, 누르면 그 낱말이 나온 다른 과목 자료를 띄운다
export type LinkMarks = { words: string[]; onWord: (word: string, at: DOMRect) => void }
export const LinkMarksContext = createContext<LinkMarks | null>(null)
