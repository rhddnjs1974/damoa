// 단어장 표 내보내기(11/19, 결정 8). 순수 함수.
// - CSV: 엑셀에서 두 번 눌러 열어도 한글이 깨지지 않게 UTF-8 BOM(EF BB BF)을 앞에 붙이고, 줄은 CRLF, 칸은 RFC 4180처럼 따옴표로 감싼다.
//   '=', '+', '-', '@'로 시작하는 칸은 엑셀이 수식으로 읽지 않게 앞에 작은따옴표를 붙인다(CSV 수식 끼워넣기 방지).
// - Anki: 'Basic' 노트 가져오기용 탭 구분 글(앞면 = 용어, 뒷면 = 뜻과 예). Anki 가져오기가 읽는 파일 머리
//   '#separator:tab', '#html:false'를 붙인다(머리를 모르는 예전 판은 '#' 줄을 주석으로 넘긴다고 알려져 있으나 확인하지 않음).
//   칸 안의 탭·줄바꿈은 공백으로 바꾼다.
import type { VocabData } from '../api/client.ts'

type Card = Partial<VocabData['cards'][number]>
const cards = (data: unknown): Card[] => {
  const c = (data as { cards?: unknown } | null)?.cards
  return Array.isArray(c) ? (c as Card[]) : []
}
const s = (v: unknown) => (typeof v === 'string' ? v : v == null ? '' : String(v))

export const BOM = '﻿'

function csvCell(v: string): string {
  let x = v.replace(/\r\n?/g, '\n')
  if (/^[=+\-@\t\r]/.test(x)) x = `'${x}`
  return /[",\n]/.test(x) || x !== x.trim() ? `"${x.replace(/"/g, '""')}"` : x
}

export function vocabCsv(data: unknown): string {
  const rows = [['용어', '뜻', '예'], ...cards(data).map((c) => [s(c.term), s(c.definition), s(c.example)])]
  return BOM + rows.map((r) => r.map(csvCell).join(',')).join('\r\n') + '\r\n'
}

const ankiCell = (v: string) => v.replace(/[\t\r\n]+/g, ' ').trim()

export function vocabAnki(data: unknown): string {
  const lines = cards(data).map((c) => {
    const back = s(c.example).trim() ? `${s(c.definition)} (예: ${s(c.example)})` : s(c.definition)
    return `${ankiCell(s(c.term))}\t${ankiCell(back)}`
  })
  return ['#separator:tab', '#html:false', ...lines].join('\n') + '\n'
}
