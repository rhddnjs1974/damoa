// 설정 화면에서 자료 찾기 실험(파일럿 M3 측정)으로 들어가는 카드
import { Link } from 'react-router-dom'
import { EXPERIMENT_PATH } from '../experiment/tasks.ts'

function SearchTaskEntry() {
  return (
    <section className="card">
      <h2>자료 찾기 실험</h2>
      <p className="muted">
        내 파일 본문 속 구절을 힌트로 받아 그 파일을 찾아 여는 짧은 실험입니다(과제 3개, 과제마다 10분). 성공 여부와 걸린 시간만 지표에 남습니다.
      </p>
      <Link to={EXPERIMENT_PATH}>실험 화면으로</Link>
    </section>
  )
}

export default SearchTaskEntry
