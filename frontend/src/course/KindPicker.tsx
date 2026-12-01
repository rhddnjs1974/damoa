// 자료 종류 고르기(12/2 최재원 선택 '종류 세 구역'). 과목 화면 세 구역 가운데 어디에 보일지가 바뀐다.
// 사용자가 고르지 않은 파일은 서버가 이름·출처로 추론한 값이 보이고 '자동'이 붙는다(이유는 마우스를 올리면 보임).
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { MATERIAL_KIND_LABEL, setMaterialKind, type FileItem, type MaterialKind } from '../api/client.ts'

const KINDS = Object.keys(MATERIAL_KIND_LABEL) as MaterialKind[]

export default function KindPicker({ file }: { file: FileItem }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (kind: MaterialKind | null) => setMaterialKind(file.id, kind),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['course-focus'] })
    },
  })
  const kind = file.material_kind ?? 'OTHER'
  const auto = file.material_kind_auto ?? true
  const title = auto ? `자동으로 정함: ${file.material_kind_reason ?? ''}` : '직접 고름'
  return (
    <span className="kind-picker" title={title}>
      <select
        value={kind}
        aria-label={`${file.filename} 자료 종류`}
        disabled={save.isPending}
        onChange={(e) => save.mutate(e.target.value as MaterialKind)}
      >
        {KINDS.map((k) => (
          <option key={k} value={k}>
            {MATERIAL_KIND_LABEL[k]}
          </option>
        ))}
      </select>
      {auto ? (
        <span className="kind-auto">자동</span>
      ) : (
        <button type="button" className="link-button" disabled={save.isPending} onClick={() => save.mutate(null)}>
          자동으로
        </button>
      )}
      {save.error && <span className="status status-error">{save.error.message}</span>}
    </span>
  )
}
