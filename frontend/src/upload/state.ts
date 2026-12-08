// 자료 올리기 공용 상태의 타입·훅·도우미(컴포넌트가 아닌 것은 여기에 둔다: 빠른 새로고침 규칙)
import type { QueryClient } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import type { FileItem, UploadResult, UploadTarget } from '../api/client.ts'
import type { ModelKey, TranscribeProgress } from '../enrich/transcribe.ts'
import type { SortedOutcome, SortedPlan } from './sorted.ts'

// job: 한 번 놓기(또는 고르기)마다 하나. 폴더를 여러 요청으로 나눠 올려도 같은 job이다
export type Uploaded = { result: UploadResult; path: string; job: number }
export type Progress = { done: number; total: number }
// 11/26 강의 녹음을 이 브라우저에서 받아 적는 중. left: 뒤에 기다리는 녹음 수
export type Transcribing = { name: string; progress: TranscribeProgress; left: number }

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
  // 12/8 판단 창 '올리지 않기': 지운 파일을 이번 올리기 목록에서 뺀다(판단할 차례에서 사라짐)
  forget: (fileId: string) => void
  panelOpen: boolean
  setPanelOpen: (open: boolean) => void
  // target: 과목 id(예전 호출 dropFrom(dt, courseId)) 또는 놓은 자리 { courseId, week, date, after }(11/19)
  dropFrom: (dataTransfer: DataTransfer, target?: string | DropTarget) => void
  pick: (list: FileList | null, target?: string | DropTarget) => void
  // 끌고 있는 칸의 안내('놓으면 OO · N주차에 넣습니다'). 페이지 전체 덮개가 기본 문구 대신 보인다. 칸을 떠나면 null
  dropHint: string | null
  setDropHint: (hint: string | null) => void
  transcribing: Transcribing | null
  cancelTranscribe: () => void
  audioModel: ModelKey
  setAudioModel: (m: ModelKey) => void
  // 이미 정리된 폴더 올리기(11/28): 정한 자리로 넣고, 자동 분류를 고른 파일은 지금처럼 판단 창으로, 녹음은 받아 적기 줄로 보낸다
  sendSorted: (plan: SortedPlan) => Promise<SortedOutcome>
}

// 놓은 자리(과목 화면 주차 칸·강의안 항목·과제 카드, 달력 날짜 칸). after: 올린 요청마다 결과 파일로 이어서 할 일
// (항목에 내 필기로 붙이기, 과제에 붙이기). 실패하면 올리기 오류처럼 판단 창에 보인다
export type DropTarget = UploadTarget & { after?: (files: FileItem[]) => Promise<unknown> }

export function toDropTarget(target?: string | DropTarget): DropTarget | undefined {
  return typeof target === 'string' ? { courseId: target } : target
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
