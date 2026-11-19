// 과목 하나의 산출물을 ZIP 하나로(11/19, 결정 8 내보내기). 산출물마다 Markdown 파일 하나, 이름은 제목에서 안전하게 만들고 겹치면 번호를 붙인다.
// 순수 함수(목록 API가 준 산출물을 그대로 받음. 서버에 저장하지 않음).
import { strToU8, zipSync, type Zippable } from 'fflate'
import type { ExportArtifact } from './blocks.ts'
import { artifactMarkdown } from './markdown.ts'
import { safeFileName, uniqueName } from './names.ts'

export function courseZipEntries(items: ExportArtifact[]): { name: string; text: string }[] {
  const used = new Set<string>()
  // 만든 순서(오래된 것부터)로 넣어 같은 제목의 번호가 만든 차례를 따르게 한다
  const sorted = [...items].sort((a, b) => a.created_at.localeCompare(b.created_at))
  return sorted.map((a) => ({ name: uniqueName(safeFileName(a.title, 'md'), used), text: artifactMarkdown(a) }))
}

export function courseZip(items: ExportArtifact[], now = new Date()): Uint8Array {
  const files: Zippable = {}
  for (const e of courseZipEntries(items)) files[e.name] = strToU8(e.text)
  return zipSync(files, { level: 6, mtime: now })
}
