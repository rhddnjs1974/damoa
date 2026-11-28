// 과목 화면의 파일마다 연결된 프로젝트(11/28 최재원 결정 '여러 곳에 속하게'). 과목 화면이 서버 응답(file_projects)을 넣어 준다
import { createContext } from 'react'

export type ProjectRef = { project_id: string; course_id: string; name: string }

export const FileProjectsContext = createContext<Record<string, ProjectRef[]>>({})
