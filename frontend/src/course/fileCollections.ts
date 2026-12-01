// 과목 화면의 파일마다 들어간 모음(12/2 '과목 파일을 모음에도 넣기'). 과목 화면이 서버 응답(file_collections)을 넣어 준다
import { createContext } from 'react'

export type CollectionRef = { course_id: string; name: string }

export const FileCollectionsContext = createContext<Record<string, CollectionRef[]>>({})
