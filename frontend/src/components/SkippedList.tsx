// 건너뛴 파일·폴더 목록(11/26, PC 로컬 폴더 후보 화면). 지우지 않고 '건너뛴 파일 N개'로 접어 두고, 펼치면 이유별로 보인다.
// 건너뛰는 규칙은 upload/skip.ts(서버와 같은 목록). 이 PC의 파일은 그대로 있고 다모아에 올리지 않았을 뿐이다
import type { SkippedItem } from '../upload/collect.ts'
import { SKIP_LABEL, type SkipReason } from '../upload/skip.ts'

const SHOW_PER_REASON = 50 // 이유마다 보이는 경로 수(정한 값). 나머지는 수만 적는다

const ORDER: SkipReason[] = ['dir', 'lock', 'backup', 'build', 'temp', 'system', 'hidden']

function SkippedList({ items }: { items: SkippedItem[] }) {
  if (items.length === 0) return null
  const folders = items.filter((s) => s.folder).length
  const files = items.length - folders
  const groups = ORDER.map((reason) => ({ reason, rows: items.filter((s) => s.reason === reason) })).filter((g) => g.rows.length > 0)
  return (
    <details className="skipped-list">
      <summary>
        건너뛴 파일 {files}개{folders > 0 && ` · 건너뛴 폴더 ${folders}개`}
      </summary>
      <p className="muted">
        작업 도구가 만든 중간 파일과 시스템·숨김 파일은 과목 자료가 아니라서 후보에 넣지 않았습니다. 이 PC의 파일은 지우지 않았습니다. 건너뛴
        폴더는 안을 읽지 않았습니다. 꼭 넣어야 하면 이름이나 확장자를 바꿔서 다시 골라 주세요.
      </p>
      {groups.map((g) => (
        <section key={g.reason} aria-label={SKIP_LABEL[g.reason]}>
          <h3>
            {SKIP_LABEL[g.reason]} {g.rows.length}개
          </h3>
          <ul className="file-list plain">
            {g.rows.slice(0, SHOW_PER_REASON).map((s) => (
              <li key={s.path}>{s.path}</li>
            ))}
            {g.rows.length > SHOW_PER_REASON && <li className="muted">외 {g.rows.length - SHOW_PER_REASON}개</li>}
          </ul>
        </section>
      ))}
    </details>
  )
}

export default SkippedList
