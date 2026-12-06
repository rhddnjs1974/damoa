import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { deleteLmsToken, getSyncState, saveLmsToken, setLmsSchool, type Me } from '../api/client.ts'
import SyncPanel from '../components/SyncPanel.tsx'
import { AnalyticsCard } from '../components/AnalyticsConsent.tsx'
import StorageCard from '../components/StorageCard.tsx'
import { AdminResetCard, DeleteAccountCard, EclassDataCard, PasswordCard } from '../components/AccountCards.tsx' // 11/20 6번 묶음
import SyncVerifyCard from '../components/SyncVerifyCard.tsx' // 11/20 6번 묶음: M1 사람 확인(팀원만)
import PricePlans from '../components/PricePlans.tsx' // 11/20 6번 묶음: 요금 안내 시안(결제 없음)
import SearchTaskEntry from '../components/SearchTaskEntry.tsx'

// 설정: 내 eClass 토큰(각자 자기 데이터, 11/15 결정)과 동기화
function TokenCard({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const [token, setToken] = useState('')
  // 사이드바와 같은 값을 쓴다: 동기화 상태를 읽었으면 그것이 me보다 새롭다
  const sync = useQuery({ queryKey: ['sync'], queryFn: getSyncState })
  const problem = sync.data?.run?.status === 'RUNNING' ? null : sync.data ? sync.data.problem : me.lms.problem
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['me'] })
    void queryClient.invalidateQueries({ queryKey: ['sync'] })
  }
  const save = useMutation({
    mutationFn: () => saveLmsToken(token),
    onSuccess: () => {
      setToken('')
      refresh()
    },
  })
  const remove = useMutation({ mutationFn: deleteLmsToken, onSuccess: refresh })
  // 12/6: 학교마다 eClass 주소가 다르다. 토큰과 eClass 데이터가 없을 때만 바꿀 수 있다(두 학교 데이터가 섞이지 않게)
  const changeSchool = useMutation({ mutationFn: setLmsSchool, onSuccess: refresh })
  const schools = me.lms.schools ?? []
  const schoolName = me.lms.school?.name

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    save.mutate()
  }

  return (
    <section className="card">
      <h2>내 eClass 연결</h2>
      {schools.length > 1 && (
        <div className="form">
          <label>
            학교
            <select
              value={me.lms.school?.key ?? ''}
              onChange={(e) => changeSchool.mutate(e.target.value)}
              disabled={!me.lms.can_change_school || changeSchool.isPending}
            >
              {!me.lms.school && <option value="">{me.lms.base_url}</option>}
              {schools.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          {!me.lms.can_change_school && (
            <p className="muted">
              학교를 바꾸려면 먼저 아래 'eClass에서 가져온 데이터만 지우기'에서 eClass 연결과 가져온 데이터를 지워 주세요.
            </p>
          )}
          {changeSchool.error && <p className="status status-error">{changeSchool.error.message}</p>}
        </div>
      )}
      <p className="muted">
        {schoolName ? `${schoolName} ` : ''}eClass({me.lms.base_url})에서 발급한 액세스 토큰을 넣으면 내 과목·과제·제출물과 교수님이 올린 강의 자료를 가져옵니다. 토큰은 암호화해서
        저장하고, 화면에 다시 보여 주지 않습니다.
      </p>
      <ol className="muted">
        <li>eClass에 로그인 → 왼쪽 "계정" → "설정"</li>
        <li>아래쪽 "새 액세스 토큰" → 용도에 "다모아" → 토큰 생성</li>
        <li>나온 토큰을 복사해 아래에 붙여 넣기</li>
      </ol>
      <p>
        상태:{' '}
        {me.lms.token_saved && problem === 'auth' ? (
          <strong className="status-error" role="alert">
            저장된 토큰으로 eClass에 연결하지 못했습니다. 만료되었거나 eClass에서 지워졌을 수 있습니다. 새 토큰을 발급해 아래에
            넣어 주세요
          </strong>
        ) : me.lms.token_saved ? (
          <strong className="status-ok">
            저장됨
            {me.lms.token_set_at && ` (${new Date(me.lms.token_set_at).toLocaleDateString('ko-KR')})`}
          </strong>
        ) : me.lms.configured ? (
          <strong>개발용 예비 토큰 사용 중(내 PC에서만)</strong>
        ) : (
          <strong className="status-error">토큰 없음</strong>
        )}
      </p>
      <form className="form" onSubmit={onSubmit}>
        <label>
          {me.lms.token_saved ? '새 토큰으로 바꾸기' : '액세스 토큰'}
          <input
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            autoComplete="off"
            placeholder="eClass에서 복사한 토큰"
            required
          />
        </label>
        {save.error && <p className="status status-error">{save.error.message}</p>}
        <div className="sync-actions">
          <button type="submit" className="primary" disabled={save.isPending || !token.trim()}>
            {save.isPending ? 'eClass에 확인하는 중…' : '확인하고 저장'}
          </button>
          {me.lms.token_saved && (
            <button type="button" onClick={() => remove.mutate()} disabled={remove.isPending}>
              토큰 지우기
            </button>
          )}
        </div>
      </form>
    </section>
  )
}

function SettingsPage({ me }: { me: Me }) {
  return (
    <div className="page">
      <div className="page-head">
        <h1>설정</h1>
        <p className="lead">
          {me.display_name} · {me.email}
        </p>
      </div>
      {/* 11/28 회의 결정: 파일럿 참가자도 eClass를 연결한다 */}
      <TokenCard me={me} />
      <SyncPanel />
      <SyncVerifyCard />
      <StorageCard />
      <AnalyticsCard me={me} />
      {/* 11/20 6번 묶음: 계정 관리(비밀번호, eClass 데이터만 지우기, 탈퇴), 관리자만 재설정 코드 */}
      <PasswordCard />
      <EclassDataCard />
      <DeleteAccountCard />
      {me.is_admin && <AdminResetCard />}
      <PricePlans where="settings" />
      <SearchTaskEntry />
    </div>
  )
}

export default SettingsPage
