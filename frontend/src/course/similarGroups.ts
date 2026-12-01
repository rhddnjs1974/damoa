// 비슷한 판 모아 보기(12/1 회의 5번 '보고서 최종'과 '보고서 진짜 최종', docs/plan-2026-12-02.md).
// 유사 파일 정리함에서 아직 처리하지 않은 쌍 가운데 두 파일이 모두 같은 목록에 있으면 한 묶음으로 모으고, 가장 최근 것을 앞에 둔다.
// 화면에서만 모은다(저장하지 않음). 실제로 묶거나 덮어쓰기는 정리함에서 한다.
import type { FileItem, SimilarPair } from '../api/client.ts'

export type FileGroup = { lead: FileItem; others: FileItem[]; pairIds: string[] }

export function groupSimilar(files: FileItem[], pairs: SimilarPair[]): FileGroup[] {
  const index = new Map(files.map((f, i) => [f.id, i]))
  const parent = files.map((_, i) => i)
  const find = (i: number): number => {
    while (parent[i] !== i) {
      parent[i] = parent[parent[i]]
      i = parent[i]
    }
    return i
  }
  // 파일 수정 시각(없으면 올린 시각). 정리함 쌍이 알려 준 값을 쓴다
  const time = new Map<string, number>()
  const pairOf = new Map<number, string[]>()
  for (const p of pairs) {
    const ia = index.get(p.a.id)
    const ib = index.get(p.b.id)
    if (ia === undefined || ib === undefined) continue
    for (const f of [p.a, p.b]) time.set(f.id, Date.parse(f.modified_at ?? f.created_at))
    const ra = find(ia)
    const rb = find(ib)
    if (ra !== rb) parent[rb] = ra
    pairOf.set(ia, [...(pairOf.get(ia) ?? []), p.id])
  }
  const groups = new Map<number, number[]>()
  files.forEach((_, i) => {
    const r = find(i)
    groups.set(r, [...(groups.get(r) ?? []), i])
  })
  const out: { first: number; group: FileGroup }[] = []
  for (const members of groups.values()) {
    const sorted = [...members].sort(
      (x, y) => (time.get(files[y].id) ?? Date.parse(files[y].created_at)) - (time.get(files[x].id) ?? Date.parse(files[x].created_at)),
    )
    out.push({
      first: Math.min(...members),
      group: {
        lead: files[sorted[0]],
        others: sorted.slice(1).map((i) => files[i]),
        pairIds: members.flatMap((i) => pairOf.get(i) ?? []),
      },
    })
  }
  return out.sort((a, b) => a.first - b.first).map((x) => x.group)
}
