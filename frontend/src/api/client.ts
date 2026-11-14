// 백엔드 API 호출 도우미. 경로는 항상 /api 로 시작한다(개발 서버가 백엔드로 프록시).

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { Accept: 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    throw new ApiError(response.status, `요청 실패 (${response.status}) ${path}`)
  }
  return (await response.json()) as T
}

export type Health = {
  status: string
  db: string
}

export function getHealth(): Promise<Health> {
  return fetchJson<Health>('/api/health')
}
