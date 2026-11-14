import { useQuery } from '@tanstack/react-query'
import { getHealth } from '../api/client.ts'
import UploadDrop from '../components/UploadDrop.tsx'

function HealthStatus() {
  const { data, error, isPending, refetch, isFetching } = useQuery({
    queryKey: ['health'],
    queryFn: getHealth,
    retry: false,
  })

  let message: string
  let tone: 'ok' | 'error' | 'pending'
  if (isPending) {
    message = '백엔드 상태 확인 중…'
    tone = 'pending'
  } else if (error) {
    message = `백엔드에 연결할 수 없습니다. backend 폴더에서 uvicorn이 실행 중인지 확인하세요. (${error.message})`
    tone = 'error'
  } else {
    message = `서버: ${data.status} · DB: ${data.db}`
    tone = data.status === 'ok' && data.db === 'ok' ? 'ok' : 'error'
  }

  return (
    <section className="card">
      <h2>개발 환경 상태</h2>
      <p className={`status status-${tone}`}>{message}</p>
      <button type="button" onClick={() => refetch()} disabled={isFetching}>
        다시 확인
      </button>
    </section>
  )
}

function HomePage() {
  return (
    <>
      <h1>홈</h1>
      <p className="lead">대학 생활에서 생기는 과제·자료·산출물을 과목 단위로 모아 관리합니다.</p>
      <UploadDrop />
      <HealthStatus />
    </>
  )
}

export default HomePage
