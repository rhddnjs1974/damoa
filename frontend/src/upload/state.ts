// 자료 올리기 공용 상태의 타입·훅·도우미(컴포넌트가 아닌 것은 여기에 둔다: 빠른 새로고침 규칙)
import type { QueryClient } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import type { UploadResult } from '../api/client.ts'

export type Uploaded = { result: UploadResult; path: string }
export type Progress = { done: number; total: number }

export type UploadState = {
  busy: boolean
  notice: string | null
  progress: Progress | null
  error: Error | null
  batches: Uploaded[][]
  dropFrom: (dataTransfer: DataTransfer, courseId?: string) => void
  pick: (list: FileList | null, courseId?: string) => void
}

export const UploadContext = createContext<UploadState | null>(null)

// 분류를 확정·수정·업로드한 뒤 다시 불러올 것들
export function refreshAfterDecision(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ['classification-metric'] })
  void queryClient.invalidateQueries({ queryKey: ['course'] })
  void queryClient.invalidateQueries({ queryKey: ['files', 'unclassified'] })
  void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  void queryClient.invalidateQueries({ queryKey: ['similar'] }) // 새로 올린 파일이 유사 파일 쌍을 만들 수 있다
}

export function useUpload(): UploadState {
  const state = useContext(UploadContext)
  if (!state) throw new Error('UploadProvider 안에서만 쓸 수 있습니다')
  return state
}

// 끌어 놓는 것이 파일(폴더 포함)인지. 글자나 링크를 끄는 것은 무시한다
export function isFileDrag(dataTransfer: DataTransfer | null): boolean {
  return Boolean(dataTransfer && Array.from(dataTransfer.types).includes('Files'))
}
