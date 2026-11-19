// 자료 올리기 공용 상태의 타입·훅·도우미(컴포넌트가 아닌 것은 여기에 둔다: 빠른 새로고침 규칙)
import type { QueryClient } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import type { FileItem, UploadResult } from '../api/client.ts'

// job: 한 번 놓기(또는 고르기)마다 하나. 폴더를 여러 요청으로 나눠 올려도 같은 job이다
export type Uploaded = { result: UploadResult; path: string; job: number }
export type Progress = { done: number; total: number }

// 처음 놓인 자리(=서버가 기록한 분류 제안). 확정·고침은 언제나 이 자리와 비교한다(서버 decide_classification과 같은 기준)
export type Place = { course_id: string | null; week_no: number | null }
export type Outcome = 'confirmed' | 'corrected'
export type Decision = { file: FileItem; original: Place; outcome: Outcome; at: number }

export function outcomeOf(file: Place, original: Place): Outcome {
  return file.course_id === original.course_id && file.week_no === original.week_no ? 'confirmed' : 'corrected'
}

export type UploadState = {
  busy: boolean
  notice: string | null
  progress: Progress | null
  error: Error | null
  batches: Uploaded[][]
  // 이번에 판단한 파일(파일 id → 결과). 화면을 옮겨도 남는다(판단 창은 앱 어디에서나 뜬다, 11/19 팀원 피드백)
  decisions: Record<string, Decision>
  // 이번에 올린 파일의 지금 자리(판단·옮기기로 바뀐 뒤). 없으면 올릴 때 받은 자리
  placed: Record<string, FileItem>
  // 판단·옮기기 결과를 적는다. original을 주지 않으면 이번에 올린 파일의 처음 자리를 쓰고, 이번에 올린 파일이 아니면 무시한다.
  // 과목이 비면(분류 안 됨) 판단 기록에서 빼서 다시 판단할 차례로 돌린다
  record: (file: FileItem, original?: Place) => void
  panelOpen: boolean
  setPanelOpen: (open: boolean) => void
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
