import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, isStaleBundle } from '../api/client.ts'
import { FeedbackButton } from './FeedbackButton.tsx'

// 화면 하나가 그리다 예외를 내도 앱 전체가 흰 화면이 되지 않게 막는다(11/19, 멘토 '가장 먼저 터지는 곳은 화면').
// 라우트 바깥(메뉴·검색창)은 그대로 두고 그 화면 자리에만 안내를 보인다. 주소가 바뀌면 key가 바뀌어 다시 그린다.

type Props = {
  children: ReactNode
  // 앱 전체를 감쌀 때는 Router·메뉴 밖이므로 홈 링크 대신 새로고침만 보인다
  whole?: boolean
  // '다시 시도' 전에 할 일. 깨진 응답이 캐시에 남아 있으면 같은 오류가 반복되므로 서버 데이터를 새로 받는다
  onReset?: () => Promise<unknown>
}

type State = { error: Error | null; resetting: boolean }

function detailOf(error: Error): string {
  const where = error instanceof ApiError && error.path ? ` (${error.path})` : ''
  return `${error.name}: ${error.message}${where}`
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, resetting: false }

  static getDerivedStateFromError(error: unknown): Partial<State> {
    return { error: error instanceof Error ? error : new Error(String(error)), resetting: false }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 개발자 도구에서 원인을 볼 수 있게만 남긴다(밖으로 보내지 않음)
    console.error('화면 오류', error, info.componentStack)
  }

  reset = async () => {
    this.setState({ resetting: true })
    try {
      await this.props.onReset?.()
    } catch {
      // 다시 받다 실패해도 화면은 다시 그려 본다(그 화면이 자기 오류 안내를 보인다)
    }
    this.setState({ error: null, resetting: false })
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    const stale = isStaleBundle(error)
    return (
      <div className={this.props.whole ? 'auth' : 'page'}>
        <section className="card page-error" role="alert">
          <h1>{stale ? '새 버전이 올라왔습니다' : '이 화면을 보여 주지 못했습니다'}</h1>
          <p>
            {stale
              ? '화면 파일이 바뀌어 이전 파일을 찾지 못했습니다. 새로고침하면 새 버전으로 열립니다.'
              : '화면을 그리다 문제가 생겼습니다. 저장한 자료는 그대로 있습니다. 다시 시도하거나 다른 화면으로 이동해 주세요.'}
          </p>
          <div className="page-error-actions">
            {stale || this.props.whole ? (
              <button type="button" className="primary" onClick={() => window.location.reload()}>
                새로고침
              </button>
            ) : (
              <>
                <button type="button" className="primary" onClick={() => void this.reset()} disabled={this.state.resetting}>
                  {this.state.resetting ? '다시 불러오는 중…' : '다시 시도'}
                </button>
                {/* 문서를 새로 불러오지 않는다(진행 중인 업로드가 끊기지 않게) */}
                {/* 이미 홈이면 주소가 같아 key가 그대로라 직접 다시 그린다 */}
                <Link to="/" onClick={() => void this.reset()}>
                  홈으로
                </Link>
                {/* 11/20 6번 묶음(후보 19): 종류를 '오류'로 미리 채운 의견 창. 경로와 브라우저만 붙고 오류 내용은 넣지 않는다 */}
                <FeedbackButton kind="bug" label="문제 알리기" className="link-button" />
              </>
            )}
          </div>
          <details>
            <summary>자세히</summary>
            <code>{detailOf(error)}</code>
          </details>
        </section>
      </div>
    )
  }
}
