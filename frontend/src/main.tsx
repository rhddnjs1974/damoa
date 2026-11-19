import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { resetAnalytics } from './analytics.ts'
import { ApiError } from './api/client.ts'
import App from './App.tsx'
import { ErrorBoundary } from './components/ErrorBoundary.tsx'
import './index.css'

// 쓰는 중에 로그인이 풀리면(만료·다른 곳에서 로그아웃) 어느 요청이든 401 → 로그인 화면으로 돌아간다
function onAuthLost(error: unknown) {
  if (error instanceof ApiError && error.status === 401) {
    resetAnalytics() // 다음 사람이 같은 브라우저를 써도 이어지지 않게
    queryClient.setQueryData(['me'], null)
  }
}

// 서버 데이터 캐시(react-query). 앱 전체에서 하나만 쓴다.
const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onAuthLost }),
  mutationCache: new MutationCache({ onError: onAuthLost }),
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      // 401은 다시 해 봐야 같으므로 바로 로그인 화면으로
      retry: (count, error) => !(error instanceof ApiError && error.status === 401) && count < 1,
    },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* 메뉴까지 그리지 못하는 오류(로그인 확인 화면, 공개 프로필 등)는 여기서 받는다 */}
    <ErrorBoundary whole>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
)
